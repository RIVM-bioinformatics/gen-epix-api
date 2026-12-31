"""Authentication service coordinating users, tokens, and identity providers.

The service creates FastAPI security dependencies, resolves identity-provider
claims to application users, and publishes configured providers. It also
supports the no-identity-provider mode through a root-user dependency.
"""

import asyncio

# FastAPI resolves these dependency defaults during request handling.
# ruff: noqa: B008
import logging
import ssl
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, TypeVar
from uuid import UUID

from fastapi import Depends, Request, Security
from fastapi.security import SecurityScopes

from gen_epix.fastapp import App, enum, exc, model
from gen_epix.fastapp.services.auth.base import BaseAuthService
from gen_epix.fastapp.services.auth.command import GetIdentityProvidersCommand
from gen_epix.fastapp.services.auth.idp_client import IdpClient
from gen_epix.fastapp.services.auth.mock_idp_client import MockIDPClient
from gen_epix.fastapp.services.auth.model import (
    Claims,
    IdentityProvider,
    IDPUser,
    OidcServerCfg,
)
from gen_epix.fastapp.services.auth.oauth_idp_client import OauthIdpClient
from gen_epix.fastapp.user_manager import BaseUserManager

_T = TypeVar("_T", bound=model.User | IDPUser)


class AuthService(BaseAuthService):
    """Encapsulates resolving identity-provider claims to authenticated application users.

    The service initializes configured identity-provider clients, exposes only
    providers marked as public when requested, and creates FastAPI dependencies
    for existing users, new users, and provider identities. When no identity
    provider is configured, it creates dependencies around the root-user path.

    Root tokens expire after the configured time-to-live by default. Setting the
    time-to-live to zero or a negative value disables that check and weakens the
    trust posture for root-user access.
    """

    DEFAULT_IS_PUBLIC_IDP = False  # Security: IDPs are not public by default
    DEFAULT_ROOT_TOKEN_TIME_TO_LIVE = (
        15 * 60
    )  # 15 minutes, to mitigate risk of leaked root tokens being used by attackers

    # Minimum time between retries of pending IDP clients from the request path,
    # so that requests with unverifiable tokens cannot trigger discovery calls on
    # every request.
    DEFAULT_PENDING_IDP_RETRY_INTERVAL_SECONDS = 30.0

    _MAX_N_IDP_CLIENTS = 5  # Maximum currently supported number of IDP clients, can be increased if needed but requires code changes

    def __init__(
        self,
        app: App,
        auto_create_new_users: bool = False,
        root_token_time_to_live: (
            int | None
        ) = None,  # None will set the default, negative value or zero will disable root token expiration
        pending_idp_retry_interval_seconds: float | None = None,
        logger: logging.Logger | None = None,
        setup_logger: logging.Logger | None = None,
        idps_cfg: list[dict[str, str | list]] | None = None,
        ssl_context: ssl.SSLContext | bool = True,
        jwt_leeway_seconds: int = 0,
        repository: None = None,
        **kwargs: Any,
    ):
        """Initialize authentication, identity-provider clients, and API dependencies.

        Configured providers are initialized immediately where possible and failed
        initializations are retained for later retry. Without providers, generated
        dependencies use the root-user fallback. Non-positive root-token TTL values
        disable root-token expiry.

        Args:
            app: Application supplying users, logging, and feature flags.
            auto_create_new_users: Whether identities without users may create users.
            root_token_time_to_live: Maximum root-token age in seconds, or a
                non-positive value to disable expiry.
            logger: Logger for authentication runtime events.
            setup_logger: Logger for service setup events.
            idps_cfg: Identity-provider client configurations.
            ssl_context: SSL context or enabled flag for provider requests.
            jwt_leeway_seconds: Clock skew in seconds tolerated when verifying the
                time claims (``exp``, ``nbf``, ``iat``) of provider JWTs.
            repository: Optional repository supplied through the base service.
        """
        super().__init__(
            app,
            repository=repository,
            logger=logger,
            setup_logger=setup_logger,
            **kwargs,
        )

        # Initialize authentication services
        self._idp_client_by_id: dict[UUID, IdpClient] = {}
        self._idp_client_by_name: dict[str, IdpClient] = {}
        self._idp_clients: list[IdpClient] = []
        self._exposed_idp_clients: list[IdpClient] = []
        self._no_auth_user: model.User
        self._no_auth_idp_client: IdpClient = MockIDPClient(logger=logger)
        self._pending_idp_client_cfgs: list[dict[str, str | list]] = []
        self._pending_idp_clients_lock = threading.Lock()
        self._retry_lock = threading.Lock()
        # IDP clients bound to the endpoint dependencies by create_user_dependencies
        self._dependency_idp_client_ids: frozenset[UUID] = frozenset()
        self._last_pending_retry_monotonic: float | None = None
        self._jwt_leeway_seconds = jwt_leeway_seconds
        self._init_idp_clients(app, idps_cfg, ssl_context)

        # Parse and set auto_create_new_users, and expose as feature flag
        self._auto_create_new_users = auto_create_new_users
        self._pending_idp_retry_interval_seconds = (
            pending_idp_retry_interval_seconds
            if pending_idp_retry_interval_seconds is not None
            else self.DEFAULT_PENDING_IDP_RETRY_INTERVAL_SECONDS
        )
        self.app.set_feature_flag(
            enum.FeatureFlag.AUTO_CREATE_NEW_USERS, auto_create_new_users
        )

        # Parse and set root_token_time_to_live
        if root_token_time_to_live is None:
            self._root_token_time_to_live = self.DEFAULT_ROOT_TOKEN_TIME_TO_LIVE
        elif root_token_time_to_live <= 0:
            # Root token expiration disabled, log this decision because it has security implications
            self._root_token_time_to_live = (
                0  # Set to 0 to indicate that root token expiration is disabled
            )
            if self._logger:
                self._logger.warning(
                    self.create_log_message(
                        "d1cbb7e8",
                        "Root token time-to-live disabled through configuration",
                    )
                )
        else:
            self._root_token_time_to_live = root_token_time_to_live

    @property
    def idp_clients(self) -> list[IdpClient]:
        """Idp clients."""
        return list(self._idp_clients)

    async def get_existing_user_from_token(self, token: str) -> model.User | None:
        """Resolve an existing application user from an identity-provider token.

        Tries each configured provider and rejects a token when none yields an
        authorized existing user. Root-user tokens are also checked against the
        configured maximum lifetime.

        Args:
            token: Bearer token supplied by a client.

        Returns:
            The authenticated existing user.

        Raises:
            AuthException: If no configured provider can authenticate an existing
                user from ``token``.
        """
        auth_error: exc.AuthException | None = None
        validated_claims = False
        for idp_client in self._idp_clients:
            try:
                jwt_claims = await idp_client.get_claims_from_jwt(token)
            except exc.AuthException as exception:
                if auth_error is None:
                    auth_error = exception
                continue
            if jwt_claims:
                validated_claims = True
                try:
                    claims = Claims(
                        claims=jwt_claims,  # type: ignore[arg-type]
                        scheme="BEARER",
                        token=token,
                        idp_client_id=idp_client.id,
                    )
                    user = await self.get_existing_user_from_claims(claims)
                    self._verify_root_user_for_token_time_to_live(claims, user)
                    return user
                except exc.UnauthorizedAuthError:
                    continue
        # No valid user found for any of the IDP clients
        if auth_error and not validated_claims:
            raise auth_error
        raise exc.UnauthorizedAuthError("665ae487")

    async def _resolve_claims_from_dependencies(
        self,
        request: Request,
        claims_by_provider: tuple[Claims | None, ...],
        claim_handler: Callable[[Claims], Awaitable[_T]],
        unauthorized_error_code: str,
    ) -> _T:
        """Resolve the first provider claim or raise the dependency's auth error.

        The dependencies supply claims only from the providers that were initialized
        when they were created. When none of those yields claims, providers that
        were initialized later are tried before the request is rejected.
        """
        for claims in claims_by_provider:
            if claims:
                return await claim_handler(claims)
        late_claims = await self._get_claims_from_late_idp_clients(request)
        if late_claims:
            return await claim_handler(late_claims)
        self._warn_unverified_user(request)
        raise exc.UnauthorizedAuthError(unauthorized_error_code)

    async def _get_claims_from_late_idp_clients(
        self, request: Request
    ) -> Claims | None:
        """Return claims from a provider initialized after the dependencies were created.

        A provider that could not be initialized at startup is kept pending and is
        not bound to the endpoint dependencies. Pending providers are retried here
        first, at most once per the configured retry interval.

        Args:
            request: Incoming request carrying the credentials to verify.

        Returns:
            Claims from the first late provider that verifies the request, or None.
        """
        await self._retry_pending_idp_clients_throttled()
        for idp_client in list(self._idp_clients):
            if idp_client.id in self._dependency_idp_client_ids:
                continue
            claims = await idp_client(request)
            if claims:
                return claims
        return None

    async def _retry_pending_idp_clients_throttled(self) -> None:
        """Retry pending providers off the event loop, at most once per interval.

        Initialization fetches discovery documents and keys with blocking HTTP
        calls, so it runs in a worker thread. Errors are logged, not raised.
        """
        with self._pending_idp_clients_lock:
            if not self._pending_idp_client_cfgs:
                return
        now = time.monotonic()
        last_retry = self._last_pending_retry_monotonic
        if (
            last_retry is not None
            and now - last_retry < self._pending_idp_retry_interval_seconds
        ):
            return
        self._last_pending_retry_monotonic = now
        try:
            await asyncio.to_thread(self._retry_pending_idp_clients)
        except Exception as exception:
            self._log_idp_retry_error(
                "8fb7844d",
                "Unexpected error while retrying pending IDPs for a request",
                exception,
            )

    def _log_idp_retry_error(
        self, log_code: str, message: str, exception: Exception
    ) -> None:
        """Log an unexpected error from a pending-provider retry."""
        if self._logger:
            self._logger.warning(
                self.create_log_message(log_code, message, exception=exception)
            )

    def create_user_dependencies(
        self,
    ) -> tuple[model.User, model.User, IDPUser]:
        """Create FastAPI dependencies for existing, new, and provider users.

        When no providers are configured, dependencies follow the root-user fallback
        path. If providers are configured but none initialized, requests still use
        provider-backed authentication and cannot fall back to the root user. Provider-
        backed dependencies support at most five configured clients. They bind the
        providers initialized at this point; pending providers are retried on the
        request path, at the configured interval, when no bound provider supplies
        claims. ``get_identity_providers`` retries pending providers separately.

        Returns:
            Dependencies for existing users, newly provisioned users, and provider
            identities, respectively.

        Raises:
            InitializationServiceError: If more than five identity providers are
                configured.
        """
        with self._pending_idp_clients_lock:
            n_pending_idp_clients = len(self._pending_idp_client_cfgs)
        if not self._idp_clients and not n_pending_idp_clients:
            return self._create_no_auth_dependencies()

        n_configured_idp_clients = len(self._idp_clients) + n_pending_idp_clients
        if n_configured_idp_clients > self._MAX_N_IDP_CLIENTS:
            msg = (
                f"Number of configured IDP clients ({n_configured_idp_clients}) exceeds "
                f"maximum supported number ({self._MAX_N_IDP_CLIENTS})"
            )
            if self._logger:
                self._logger.error(self.create_log_message("ba1e6d14", msg))
            raise exc.InitializationServiceError("194759ad", msg)

        self._dependency_idp_client_ids = frozenset(x.id for x in self._idp_clients)
        if not self._idp_clients:
            return self._create_pending_idp_dependencies()

        # Init get_current_user function definition and environment
        # TODO: generate get_current_user and get_new_user functions
        # dynamically based on number of authentication services
        n_idp_clients = len(self._idp_clients)
        if self._logger:
            self._logger.info(
                self.create_log_message(
                    "1e3d75cb",
                    "Generating user authentication function per security base",
                )
            )

        # Providers initialized later are tried by _get_claims_from_late_idp_clients
        idp_client_list = self._idp_clients + (
            [None] * (self._MAX_N_IDP_CLIENTS - len(self._idp_clients))
        )

        async def get_current_user1(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
        ) -> model.User:
            """Return current user1."""
            return await self._resolve_claims_from_dependencies(
                request, (claims_0,), self.get_existing_user_from_claims, "93e20d00"
            )

        async def get_new_user1(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
        ) -> model.User:
            """Return new user1."""
            return await self._resolve_claims_from_dependencies(
                request, (claims_0,), self.get_new_user_from_claims, "0bc81b09"
            )

        async def get_idp_user1(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
        ) -> IDPUser:
            """Return idp user1."""
            return await self._resolve_claims_from_dependencies(
                request, (claims_0,), self.get_idp_user_from_claims, "94254114"
            )

        async def get_current_user2(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
        ) -> model.User:
            """Return current user2."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1),
                self.get_existing_user_from_claims,
                "45a21268",
            )

        async def get_new_user2(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
        ) -> model.User:
            """Return new user2."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1),
                self.get_new_user_from_claims,
                "55fcd25b",
            )

        async def get_idp_user2(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
        ) -> IDPUser:
            """Return idp user2."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1),
                self.get_idp_user_from_claims,
                "6f9e825f",
            )

        async def get_current_user3(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
        ) -> model.User:
            """Return current user3."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2),
                self.get_existing_user_from_claims,
                "5c471bf9",
            )

        async def get_new_user3(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
        ) -> model.User:
            """Return new user3."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2),
                self.get_new_user_from_claims,
                "2cc43625",
            )

        async def get_idp_user3(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
        ) -> IDPUser:
            """Return idp user3."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2),
                self.get_idp_user_from_claims,
                "5b18f27e",
            )

        async def get_current_user4(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
        ) -> model.User:
            """Return current user4."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3),
                self.get_existing_user_from_claims,
                "ee9803d2",
            )

        async def get_new_user4(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
        ) -> model.User:
            """Return new user4."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3),
                self.get_new_user_from_claims,
                "8bcef011",
            )

        async def get_idp_user4(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
        ) -> IDPUser:
            """Return idp user4."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3),
                self.get_idp_user_from_claims,
                "4c7b18ec",
            )

        async def get_current_user5(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
            claims_4: Claims = Depends(idp_client_list[4]),
        ) -> model.User:
            """Return current user5."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3, claims_4),
                self.get_existing_user_from_claims,
                "af2370e8",
            )

        async def get_new_user5(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
            claims_4: Claims = Depends(idp_client_list[4]),
        ) -> model.User:
            """Return new user5."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3, claims_4),
                self.get_new_user_from_claims,
                "d4a829df",
            )

        async def get_idp_user5(
            request: Request,
            _security_scopes: SecurityScopes,
            claims_0: Claims = Depends(idp_client_list[0]),
            claims_1: Claims = Depends(idp_client_list[1]),
            claims_2: Claims = Depends(idp_client_list[2]),
            claims_3: Claims = Depends(idp_client_list[3]),
            claims_4: Claims = Depends(idp_client_list[4]),
        ) -> IDPUser:
            """Return idp user5."""
            return await self._resolve_claims_from_dependencies(
                request,
                (claims_0, claims_1, claims_2, claims_3, claims_4),
                self.get_idp_user_from_claims,
                "be1b8ad7",
            )

        get_idp_user_functions = [
            get_idp_user1,
            get_idp_user2,
            get_idp_user3,
            get_idp_user4,
            get_idp_user5,
        ]
        get_current_user_functions = [
            get_current_user1,
            get_current_user2,
            get_current_user3,
            get_current_user4,
            get_current_user5,
        ]
        get_new_user_functions = [
            get_new_user1,
            get_new_user2,
            get_new_user3,
            get_new_user4,
            get_new_user5,
        ]

        # Create CurrentUser/NewUser, injecting get_current_user/get_new_user
        return self._create_user_dependencies_from_callables(
            n_idp_clients,
            get_idp_user_functions,
            get_current_user_functions,
            get_new_user_functions,
        )

    def _create_pending_idp_dependencies(
        self,
    ) -> tuple[model.User, model.User, IDPUser]:
        """Create provider-backed dependencies while all configured providers are pending.

        Requests retry pending providers before they are rejected. No request in this
        state can fall back to the root user.

        Returns:
            Dependencies for existing users, newly provisioned users, and provider
            identities, respectively.
        """

        async def get_current_user(
            request: Request, _security_scopes: SecurityScopes
        ) -> model.User:
            """Resolve an existing user after retrying pending providers."""
            return await self._resolve_claims_from_dependencies(
                request,
                (),
                self.get_existing_user_from_claims,
                "93e20d00",
            )

        async def get_new_user(
            request: Request, _security_scopes: SecurityScopes
        ) -> model.User:
            """Resolve a new user after retrying pending providers."""
            return await self._resolve_claims_from_dependencies(
                request,
                (),
                self.get_new_user_from_claims,
                "0bc81b09",
            )

        async def get_idp_user(
            request: Request, _security_scopes: SecurityScopes
        ) -> IDPUser:
            """Resolve a provider identity after retrying pending providers."""
            return await self._resolve_claims_from_dependencies(
                request,
                (),
                self.get_idp_user_from_claims,
                "94254114",
            )

        return self._create_user_dependencies_from_callables(
            1,
            [get_idp_user],
            [get_current_user],
            [get_new_user],
        )

    def _create_no_auth_dependencies(self) -> tuple[model.User, model.User, IDPUser]:
        """Create FastAPI dependencies for the no-identity-provider fallback.

        Existing-user requests receive the root user if request claims cannot resolve
        an application user. New-user requests still require usable claims.

        Returns:
            Dependencies for existing users, newly provisioned users, and provider
            identities, respectively.

        Raises:
            InitializationServiceError: If the application has no user manager to
                create the root user.
        """
        user_manager = self.app.user_manager
        if not user_manager:
            raise exc.InitializationServiceError(
                "b44906d1",
                "No authentication services configured and no user generator provided",
            )
        self._no_auth_user = user_manager.create_root_user_from_claims({})

        async def dummy_get_existing_user(
            request: Request, _security_scopes: SecurityScopes
        ) -> model.User:
            """Dummy get existing user."""
            claims = await self._no_auth_idp_client(request)
            if claims:
                user = await self.get_existing_user_from_claims(
                    claims, request_userinfo=False
                )
                if user:
                    return user
            return self._no_auth_user

        async def dummy_get_new_user(
            request: Request, _security_scopes: SecurityScopes
        ) -> model.User:
            """Dummy get new user."""
            claims = await self._no_auth_idp_client(request)
            if claims:
                user = await self.get_new_user_from_claims(
                    claims, request_userinfo=False
                )
                if user:
                    return user
            raise exc.UnauthorizedAuthError(
                "05dcbc82", "Unable to create user due to missing header or claims"
            )

        registered_user_dependency: model.User = Annotated[  # type: ignore
            model.User,
            Security(dummy_get_existing_user, scopes=["openid", "profile"]),
        ]
        new_user_dependency: model.User = Annotated[  # type: ignore
            model.User,
            Security(dummy_get_new_user, scopes=["openid", "profile"]),
        ]
        idp_user_dependency: IDPUser = Annotated[  # type: ignore
            IDPUser,
            Security(dummy_get_new_user, scopes=["openid", "profile"]),
        ]

        return registered_user_dependency, new_user_dependency, idp_user_dependency

    def _warn_unverified_user(self, request: Request) -> None:
        """Warn that no identity provider verified the request.

        Logs the method and path with the names of the initialized and the
        pending providers, so that a provider missing since startup is visible.
        """
        if self._logger:
            with self._pending_idp_clients_lock:
                pending_idps = sorted(
                    str(x.get("name")) for x in self._pending_idp_client_cfgs
                )
            self._logger.warning(
                self.create_log_message(
                    "f8853e9e",
                    "Unable to verify provided user",
                    method=request.method,
                    path=request.url.path,
                    idps=sorted(self._idp_client_by_name),
                    pending_idps=pending_idps,
                )
            )

    def _create_user_dependencies_from_callables(
        self,
        n_idp_clients: int,
        get_idp_user_functions: list[Callable],
        get_current_user_functions: list[Callable],
        get_new_user_functions: list[Callable],
    ) -> tuple[model.User, model.User, IDPUser]:
        """Build security dependencies from provider-specific resolver callables.

        Args:
            n_idp_clients: Number of configured identity providers.
            get_idp_user_functions: Provider identity resolver functions.
            get_current_user_functions: Existing-user resolver functions.
            get_new_user_functions: New-user resolver functions.

        Returns:
            Dependencies for existing users, newly provisioned users, and provider
            identities, respectively.

        Raises:
            InitializationServiceError: If no resolver exists for the configured
                number of identity providers.
        """
        if n_idp_clients > len(get_current_user_functions):
            msg = (
                f"More than {len(get_current_user_functions)} "
                f"({n_idp_clients}) not implemented"
            )
            if self._logger:
                self._logger.error(self.create_log_message("d6f4ede7", msg))
            raise exc.InitializationServiceError("7341942b", msg)
        registered_user_dependency: model.User = Annotated[  # type: ignore
            model.User,
            Security(
                get_current_user_functions[n_idp_clients - 1],
                scopes=["openid", "profile"],
            ),
        ]
        new_user_dependency: model.User = Annotated[  # type: ignore
            model.User,
            Security(
                get_new_user_functions[n_idp_clients - 1],
                scopes=["openid", "profile"],
            ),
        ]
        idp_user_dependency: IDPUser = Annotated[  # type: ignore
            IDPUser,
            Security(
                get_idp_user_functions[n_idp_clients - 1],
                scopes=["openid", "profile"],
            ),
        ]

        return registered_user_dependency, new_user_dependency, idp_user_dependency

    def get_identity_providers(
        self,
        cmd: GetIdentityProvidersCommand,
    ) -> list[IdentityProvider]:
        """Return identity providers."""
        try:
            self._retry_pending_idp_clients()
        except Exception as exception:
            # ensure this call never raises because of IDP initialization attempts
            self._log_idp_retry_error(
                "b2c6a1d4",
                "Unexpected error while retrying pending IDPs",
                exception,
            )
        identity_providers = [x.get_identity_provider() for x in self._idp_clients]
        if cmd.public:
            return [x for x in identity_providers if x.public]
        return identity_providers

    async def get_idp_user_from_claims(self, claims: Claims) -> IDPUser:
        """Return idp user from claims."""
        claims_dict = claims.claims
        issuer: str = claims_dict["iss"]  # type: ignore
        sub: str = claims_dict["sub"]  # type: ignore

        return IDPUser(issuer=issuer, sub=sub)

    async def get_new_user_from_claims(
        self, claims: Claims, request_userinfo: bool = True
    ) -> model.User:
        """Construct a new application user from provider claims.

        Optionally enriches claims from the provider userinfo endpoint before asking
        the configured user manager to construct the user.

        Args:
            claims: Validated identity-provider claims and token metadata.
            request_userinfo: Whether to request additional provider userinfo claims.

        Returns:
            Newly constructed application user.

        Raises:
            UnauthorizedAuthError: If the user manager cannot construct a user.
        """
        # Get userinfo
        if request_userinfo:
            claims.claims.update(
                self._idp_client_by_id[claims.idp_client_id].get_claims_from_userinfo(
                    claims.token
                )
            )
        # Create user obj
        user_manager = self.app.user_manager
        if user_manager:
            # Use user manager to create user
            new_user = user_manager.construct_user_instance_from_claims(claims.claims)
            if new_user is None:
                if self._logger:
                    self._logger.warning(
                        self.create_log_message(
                            "c1e4f2b3",
                            "User manager could not create user from claims",
                            claim_keys=sorted(claims.claims),
                        )
                    )
                raise exc.UnauthorizedAuthError(
                    "1dabe07d", "Unable to create user from claims"
                )
        else:
            # No user manager configured, create user obj directly from claims
            new_user = model.User(**claims.claims)  # type: ignore
        return new_user

    def _verify_root_user_for_token_time_to_live(
        self, claims: Claims, user: model.User
    ) -> None:
        """Reject expired root-user tokens when root-token expiry is enabled.

        Non-root users are unaffected. A zero TTL disables this check, which weakens
        the root-user trust posture and is logged during service initialization.

        Args:
            claims: Claims containing the token issue-at timestamp.
            user: Authenticated user represented by the claims.

        Raises:
            UnauthorizedAuthError: If a root token exceeds the configured TTL.
        """
        if self._root_token_time_to_live == 0:
            # No root token time to live configured, no need to verify
            return
        if not self.app.user_manager.is_root_user(user):
            # Not a root user, no need to verify
            return
        token_iat: int = claims.claims.get("iat", 0)
        if (
            token_iat == 0
            or int(time.time()) - token_iat <= self._root_token_time_to_live
        ):
            # Token is not too old, allow authentication
            return
        # Token is too old, log and reject authentication
        if self._logger:
            self._logger.warning(
                self.create_log_message(
                    "548f1e15",
                    "Root token lifetime longer than root token max time to live, rejecting authentication",
                    token_iat=token_iat,
                )
            )
        raise exc.UnauthorizedAuthError(
            "bb487982",
            f"Root tokens must have a lifetime of less than {self._root_token_time_to_live} seconds",
        )

    async def get_existing_user_from_claims(
        self, claims: Claims, request_userinfo: bool = True
    ) -> model.User:
        """Return existing user from claims."""
        issuer: str = claims.claims["iss"]  # type: ignore
        sub: str = claims.claims["sub"]  # type: ignore
        user_manager: BaseUserManager = self.app.user_manager
        user_key = self._generate_user_key_from_claims(
            claims, request_userinfo, sub, user_manager
        )
        user: model.User = None
        try:
            # Retrieve existing user
            user = user_manager.retrieve_user_by_key(user_key)
            try:
                # Retrieve user name from claims and update if necessary
                new_user_name = user_manager.get_user_name_from_claims(claims.claims)
                if new_user_name:
                    updated_user = user_manager.update_user_name(user, new_user_name)
                    if updated_user:
                        user = updated_user
            except exc.DomainException as exception:
                if self._logger:
                    self._logger.error(
                        self.create_log_message(
                            "a7d93f8c",
                            "Failed to update user name from claims",
                            issuer=issuer,
                            sub=sub,
                            user_key=user_key,
                            exception=exception,
                        )
                    )
            self._verify_root_user_for_token_time_to_live(claims, user)

            return user

        except exc.NoResultsError as exception:
            # User does not exist
            if self._logger:
                self._logger.warning(
                    self.create_log_message(
                        "ec9625ad",
                        "User not found",
                        issuer=issuer,
                        sub=sub,
                        user_key=user_key,
                    )
                )

            # Check if this is the root user, if so create it and and its dependencies
            if user_manager.is_root_user_claims(claims.claims):
                if self._logger:
                    self._logger.warning(
                        self.create_log_message(
                            "d4f37b85",
                            "User is root user, creating",
                            issuer=issuer,
                            sub=sub,
                            user_key=user_key,
                        )
                    )
                return user_manager.create_root_user_from_claims(claims.claims)

            # Auto-create the user if configured
            if self._auto_create_new_users:
                return self._auto_create_new_user(
                    claims, issuer, sub, user_manager, user_key
                )

            raise exc.UnauthorizedAuthError(
                "f14da79c",
                f"User ({user_key}) does not exist and auto-creation is disabled",
            ) from exception

    def _auto_create_new_user(
        self,
        claims: Claims,
        issuer: str,
        sub: str,
        user_manager: BaseUserManager,
        user_key: str,
    ) -> model.User:
        """Auto create new user."""
        try:
            user = user_manager.auto_create_new_user(claims.claims)
            if user is None:
                raise exc.UnauthorizedAuthError(
                    "61a09279", f"Failed to auto-create user ({user_key}) from claims"
                )
            if self._logger:
                self._logger.info(
                    self.create_log_message(
                        "fe8bfbd0",
                        "Auto-created user",
                        issuer=issuer,
                        sub=sub,
                        user_key=user_key,
                    )
                )
            return user
        except Exception as exception:
            if self._logger:
                self._logger.error(
                    self.create_log_message(
                        "08e3c18b",
                        "Could not auto-create user",
                        issuer=issuer,
                        sub=sub,
                        user_key=user_key,
                        exception=exception,
                    )
                )
            raise exc.UnauthorizedAuthError(
                "daa7920f", f"Failed to auto-create user ({user_key}) from claims"
            )

    def _generate_user_key_from_claims(
        self,
        claims: Claims,
        request_userinfo: bool,
        sub: str,
        user_manager: BaseUserManager | None,
    ) -> str:
        """Derive the user-manager lookup key from identity-provider claims.

        Args:
            claims: Claims used to derive the user key.
            request_userinfo: Whether userinfo may be used to fill missing claims.
            sub: Provider subject logged when no key can be derived.
            user_manager: User manager responsible for deriving the key.

        Returns:
            Stable user lookup key derived from claims.

        Raises:
            UnauthorizedAuthError: If no user manager or user key is available.
        """
        if not user_manager:
            # No user generator configured
            raise exc.UnauthorizedAuthError("cd3d76d6")

        user_key = user_manager.get_user_key_from_claims(claims.claims)
        if not user_key and request_userinfo:
            claims.claims.update(
                self._idp_client_by_id[claims.idp_client_id].get_claims_from_userinfo(
                    claims.token
                )
            )
            user_key = user_manager.get_user_key_from_claims(claims.claims)
        if not user_key:
            if self._logger:
                self._logger.warning(
                    self.create_log_message(
                        "d3b7e9f1",
                        "No user key found in claims",
                        sub=sub,
                        user_key=user_key,
                    )
                )
            raise exc.UnauthorizedAuthError("fd116007")
        return user_key

    def _init_idp_client(
        self, idp_cfg: dict[str, str | list], ssl_context: ssl.SSLContext | bool = True
    ) -> IdpClient | None:
        """Initialize one identity-provider client from its configuration.

        Unsupported protocols are configuration errors and propagate. Other provider
        initialization failures are logged and returned as ``None`` for retry.

        Args:
            idp_cfg: Identity-provider configuration.
            ssl_context: Default SSL context or enabled flag for provider requests.

        Returns:
            Initialized provider client, or ``None`` for a retryable setup failure.

        Raises:
            NotImplementedError: If the configured authentication protocol is not
                supported.
        """
        try:
            protocol = enum.AuthProtocol[str(idp_cfg["protocol"])]
            if protocol == enum.AuthProtocol.OIDC:
                server_cfg: dict[str, Any] = {
                    **idp_cfg,
                    "jwt_leeway_seconds": self._jwt_leeway_seconds,
                }
                # TODO: only select actual discovery doc keys, should be class variable of OidcServerCfg containing a set of property names
                discovery_doc = {
                    x: y
                    for x, y in server_cfg.items()
                    if x in set(OidcServerCfg.model_fields.keys())
                }
                idp_client = OauthIdpClient(
                    OidcServerCfg(**server_cfg),
                    logger=self._logger,
                    log_item_class=self.app.log_item_class,
                    discovery_doc=discovery_doc,
                    ssl_context=idp_cfg.get("ssl_context", ssl_context),  # type: ignore
                )
                return idp_client
            raise NotImplementedError(
                f"Initialization of Protocol {protocol.value} not implemented"
            )
        except NotImplementedError as not_implemented_error:
            if self._logger:
                self._logger.error(
                    self.create_log_message(
                        "9f5b6c3e",
                        f"IDP {idp_cfg.get('name')} could not be initialized",
                        exception=not_implemented_error,
                    )
                )
            raise NotImplementedError from not_implemented_error
        except Exception as exception:
            if self._logger:
                self._logger.warning(
                    self.create_log_message(
                        "e2c6f4a5",
                        f"IDP {idp_cfg.get('name')} could not be initialized",
                        exception=exception,
                    )
                )
        return None

    def _init_idp_clients(
        self,
        app: App,
        idp_cfgs: list[dict[str, str | list]] | None,
        ssl_context: ssl.SSLContext | bool,
    ) -> None:
        """Initialize configured identity-provider clients and queue retryable failures.

        Args:
            app: Application used for logging and configuration validation.
            idp_cfgs: Identity-provider configurations, if any.
            ssl_context: Default SSL context or enabled flag for provider requests.

        Raises:
            InitializationServiceError: If provider names or labels are duplicated.
            NotImplementedError: If a configured protocol is unsupported.
        """
        # Parse input
        logger = app.logger
        if not idp_cfgs:
            idp_cfgs = []
        self._validate_idp_cfgs(app, idp_cfgs)
        # Try to initialize all IDP clients
        for idp_cfg in idp_cfgs:
            # Attempt to initialize IDP client
            idp_client = self._init_idp_client(idp_cfg, ssl_context=ssl_context)
            if not idp_client:
                # Initialization failed, add to pending list
                with self._pending_idp_clients_lock:
                    self._pending_idp_client_cfgs.append(idp_cfg)
                continue
            # Add initialized IDP client to lists and dicts
            idp_name: str = idp_cfg["name"]  # type: ignore[assignment]
            is_public: bool = idp_cfg.get("is_exposed", self.DEFAULT_IS_PUBLIC_IDP)  # type: ignore[assignment]
            self._idp_clients.append(idp_client)
            self._idp_client_by_id[idp_client.id] = idp_client
            self._idp_client_by_name[idp_name] = idp_client
            if is_public:
                self._exposed_idp_clients.append(idp_client)
            # Log successful initialization
            if logger:
                logger.info(
                    app.create_log_message(
                        "7e0b64cc",
                        f"IDP client {idp_name} initialized",
                    )
                )

    def _validate_idp_cfgs(
        self, app: App, idp_cfgs: list[dict[str, str | list]]
    ) -> None:
        """Validate that configured provider names and labels are unique.

        Args:
            app: Application used to log invalid configuration.
            idp_cfgs: Identity-provider configurations to validate.

        Raises:
            InitializationServiceError: If a provider name or label is duplicated.
        """
        for key in ["name", "label"]:
            duplicate_values: set[str] = set()
            seen_values: set[str] = set()
            for x in idp_cfgs:
                value: str = x[key]  # type: ignore[assignment]
                if value in seen_values:
                    duplicate_values.add(value)
                else:
                    seen_values.add(value)
            if duplicate_values:
                duplicate_values_str = ", ".join(sorted(duplicate_values))
                msg = f"Authentication services do not have unique {key}: {duplicate_values_str}"
                if app.logger:
                    app.logger.error(app.create_log_message("d4e8f3b1", msg))
                raise exc.InitializationServiceError("85447b4a", msg)

    def _retry_pending_idp_clients(self) -> None:
        """Retry pending idp clients."""
        # A non-blocking acquire is required, so a blocking `with` is not equivalent.
        if not self._retry_lock.acquire(blocking=False):  # pylint: disable=consider-using-with
            return
        try:
            self._initialize_pending_clients()
        finally:
            self._retry_lock.release()

    def _initialize_pending_clients(self) -> None:
        """Initialize pending identity-provider clients."""
        with self._pending_idp_clients_lock:
            if not self._pending_idp_client_cfgs:
                return
            retry_clients = list(self._pending_idp_client_cfgs)
        for idp_cfg in retry_clients:
            idp_name: str = idp_cfg["name"]  # type: ignore[assignment]
            # Avoid re-adding existing clients: remove their pending entry and skip them.
            if idp_name in self._idp_client_by_name:
                with self._pending_idp_clients_lock:
                    try:
                        self._pending_idp_client_cfgs.remove(idp_cfg)
                    except ValueError:
                        pass
                continue
            # Attempt to initialize IDP client
            idp_client = self._init_idp_client(idp_cfg)
            if not idp_client:
                # Could not be initialized
                continue
            # Add newly initialized client
            self._idp_client_by_id[idp_client.id] = idp_client
            self._idp_client_by_name[idp_name] = idp_client
            is_public: bool = idp_cfg.get("is_exposed", self.DEFAULT_IS_PUBLIC_IDP)  # type: ignore[assignment]
            if is_public:
                self._exposed_idp_clients.append(idp_client)
            self._idp_clients.append(idp_client)
            # Remove the pending entry after the initialized client is visible.
            with self._pending_idp_clients_lock:
                try:
                    self._pending_idp_client_cfgs.remove(idp_cfg)
                except ValueError:
                    pass
            # Log
            if self._logger:
                self._logger.info(
                    self.create_log_message(
                        "c3f4e2b1",
                        f"IDP {idp_cfg.get('name')} initialized after retry",
                    )
                )

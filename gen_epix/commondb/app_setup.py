"""Create and configure the FastAPI transport application for a commondb app."""

import logging
import os
from collections.abc import Callable
from typing import Any, NoReturn

from dynaconf import Dynaconf
from fastapi import FastAPI, Request, Response
from fastapi.concurrency import asynccontextmanager
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import ValidationError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from gen_epix.commondb.api.exc import generate_handle_exception_function
from gen_epix.commondb.api.router import create_routers
from gen_epix.fastapp import App
from gen_epix.fastapp.api.openapi import create_custom_openapi_function
from gen_epix.fastapp.middleware import limiter
from gen_epix.fastapp.middleware.handle_auth_exception import (
    HandleAuthExceptionMiddleware,
)
from gen_epix.fastapp.middleware.update_response_header import (
    UpdateResponseHeaderMiddleware,
)


def create_fast_api(
    app: App,
    create_routers_fn: Callable = create_routers,
    handle_exception: Callable[[str, Any, Exception], NoReturn] | None = None,
    setup_logger: logging.Logger | None = None,
    api_logger: logging.Logger | None = None,
    debug: bool = False,
    **kwargs: Any,
) -> FastAPI:
    """Build a FastAPI app with commondb routers, middleware, and lifecycle hooks.

    Args:
        app: Composed domain application serving command requests.
        create_routers_fn: Factory that creates commondb API routers.
        handle_exception: Optional adapter that translates command exceptions.
        setup_logger: Optional logger for application lifecycle events.
        api_logger: Optional logger for API exception and authentication events.
        debug: Whether to omit production security middleware.
        **kwargs: Optional OpenAPI tag and schema customization settings.

    Returns:
        Configured FastAPI application mounted with versioned commondb routers.
    """
    cfg: dict | Dynaconf = app.cfg

    # Set up lifespan
    @asynccontextmanager
    async def lifespan(fast_api: FastAPI) -> Any:
        """Log application start and shutdown around the FastAPI lifespan.

        Args:
            fast_api: FastAPI instance whose lifespan is being managed.

        Yields:
            Control while the FastAPI application serves requests.
        """
        if setup_logger:
            setup_logger.info(
                app.create_log_message(
                    "a49dedfc",
                    {"status": "STARTED_APP"},  # type: ignore[arg-type]
                )
            )
        try:
            yield
        finally:
            if setup_logger:
                setup_logger.info(
                    app.create_log_message(
                        "dcabb0ac",
                        {"status": "STOPPING_APP"},  # type: ignore[arg-type]
                    )
                )

    # Initialize fast_api
    fast_api = FastAPI(
        separate_input_output_schemas=False,
        swagger_ui_init_oauth={"usePkceWithAuthorizationCodeGrant": True},
        openapi_tags=kwargs.get(
            "openapi_tags",
            [
                {
                    "name": "core",
                    "description": "Core functionality",
                }
            ],
        ),
        lifespan=lifespan,
    )

    # Add middleware
    # TODO: make this a feature flag rather than environment variable
    ratelimit_enabled = os.environ.get("RATELIMIT_ENABLED", "1").upper() not in (
        "0",
        "FALSE",
    )
    if not debug and ratelimit_enabled:
        # Rate limiting
        # TODO: the rate limiter is currently taken from the limiter package, where it is constructed with a default limit. Instead, it should be constructed here and with a default limit that can be overriden through an env variable.
        fast_api.state.limiter = limiter.LIMITER
        fast_api.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
        # The SlowAPIMiddleware is added to fast_api globally to limit the number of requests
        # The limiter can be applied to specific routes by adding the decorator @limiter.limit
        fast_api.add_middleware(SlowAPIMiddleware)

        # GZip compression
        fast_api.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

    # Response header handling
    if not debug:
        exception_headers: list[tuple[set[str], dict[str, str]]] = [
            (
                {"/docs/oauth2-redirect"},
                dict(cfg["api"]["http_header"]["auth"]),
            ),
            (
                {"/docs", "/redoc"},
                dict(cfg["api"]["http_header"]["openapi"]),
            ),
        ]
        fast_api.add_middleware(
            UpdateResponseHeaderMiddleware,
            general_headers=dict(cfg["api"]["http_header"]["general"]),
            exception_headers=exception_headers,
        )
    # Handling of authentication exceptions
    if not debug:
        fast_api.add_middleware(
            HandleAuthExceptionMiddleware,
            fast_app=app,
            logger=api_logger,
        )

    # A command that a route builds from a valid request body can still fail its
    # own validation, e.g. a validator that the request model does not copy.
    # FastAPI only turns errors in the request body itself into 422, so without
    # this handler such a client error would surface as a 500. Errors raised while
    # a command is handled are already turned into HTTP errors by the route's
    # exception handling, so this handler does not hide server-side bugs.
    fast_api.add_exception_handler(
        ValidationError, _create_validation_error_handler(api_logger)
    )

    # Add routers
    app_handle_exception = handle_exception or generate_handle_exception_function(
        app=app, logger=api_logger
    )
    routers = create_routers_fn(
        app=app,
        handle_exception=app_handle_exception,
    )
    for router in routers:
        fast_api.include_router(router, prefix=cfg["api"]["route"]["v1"])

    # Redirect root to default route
    @fast_api.get("/")
    async def redirect() -> Response:
        """Redirect the root path to the configured default API route.

        Returns:
            Redirect response targeting the configured default route.
        """
        response = RedirectResponse(url=cfg["api"]["default_route"])
        return response

    # Update OpenAPI schema generator function
    if kwargs.pop("update_openapi_schema", False):
        update_openapi_kwargs = dict(kwargs.pop("update_openapi_kwargs", {}))
        get_open_api_kwargs = dict(update_openapi_kwargs.pop("get_openapi_kwargs", {}))
        get_open_api_kwargs.update({"routes": fast_api.routes})
        custom_openapi_fn = create_custom_openapi_function(
            get_open_api_kwargs,
            fix_schema=update_openapi_kwargs.get("fix_schema", False),
            auth_service=update_openapi_kwargs.get("auth_service"),
        )
        setattr(fast_api, "openapi", custom_openapi_fn)

    return fast_api


def _create_validation_error_handler(
    logger: logging.Logger | None,
) -> Callable[[Request, Exception], Any]:
    """Create a handler that answers an unhandled pydantic ValidationError with 422.

    The response has the same shape as FastAPI's own request validation errors,
    without the input values.

    Args:
        logger: Optional logger that receives a warning per handled error.

    Returns:
        An exception handler for `FastAPI.add_exception_handler`.
    """

    async def handle_validation_error(
        request: Request, exception: Exception
    ) -> JSONResponse:
        """Return the validation errors of the exception as a 422 response."""
        assert isinstance(exception, ValidationError)
        errors = exception.errors(
            include_url=False, include_context=False, include_input=False
        )
        if logger:
            logger.warning(
                "Validation error in %s %s: %s",
                request.method,
                request.url.path,
                errors,
            )
        return JSONResponse(
            status_code=422, content={"detail": jsonable_encoder(errors)}
        )

    return handle_validation_error

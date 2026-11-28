"""Compose commondb applications from configured services, repositories, and policies."""

import datetime
import logging
import traceback

# pylint: disable=unused-import-alias
from collections.abc import Callable, Iterable
from enum import Enum
from typing import Any, Hashable, cast

from dynaconf import Dynaconf  # type: ignore[import-untyped]

from gen_epix import fastapp
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.commondb.base_env import BaseAppComposer
from gen_epix.commondb.config import AppCfg
from gen_epix.commondb.domain import DOMAIN, enum, exc, model
from gen_epix.commondb.domain.model import SORTED_SERVICE_TYPES
from gen_epix.commondb.domain.policy import BasePolicyDecisionPoint, RoleGenerator
from gen_epix.commondb.domain.service import (
    BaseAbacService,
    BaseAuthService,
    BaseOrganizationService,
    BaseRbacService,
    BaseSystemService,
    BaseUserManager,
)
from gen_epix.commondb.policies import PolicyDecisionPoint
from gen_epix.commondb.repositories.dict_modifier import CommondbDictModelModifier
from gen_epix.commondb.repositories.sa_mapper import CommondbSAMapperFactory
from gen_epix.commondb.services import UserManager
from gen_epix.fastapp import BaseRepository, BaseService, Domain, create_ssl_context
from gen_epix.fastapp.repositories import DictRepository, SARepository


class App(fastapp.App):
    """Encapsulates the commondb FastAPI application with specialized property types.

    The specialized properties provide more specific types and linter support.
    """

    @property
    def cfg(self) -> Dynaconf:
        """Loaded Dynaconf settings object."""
        return super().cfg


class AppComposer(BaseAppComposer):
    """Encapsulates composition of the commondb application by wiring services, repositories, and policies."""

    def __init__(
        self,
        app_cfg: AppCfg,
        domain: Domain | None = None,
        sorted_service_types: tuple[Enum, ...] | None = None,
        role_generator_class: type[RoleGenerator] | None = None,
        user_manager_class: type[BaseUserManager] | None = None,
        pdp_class: type[BasePolicyDecisionPoint] | None = None,
        model_class_map: dict[type[fastapp.Model], type[fastapp.Model]] | None = None,
        command_class_map: (
            dict[type[fastapp.Command], type[fastapp.Command]] | None
        ) = None,
        policy_class_map: (
            dict[type[fastapp.Policy], type[fastapp.Policy]] | None
        ) = None,
        feature_flag_enum_classes: tuple[type[Enum], ...] | None = None,
        log_any: bool = True,
        log_setup: bool = True,
        **kwargs: Any,
    ):
        """Initialize the composer, parse configuration, and compose the application.

        Args:
            app_cfg: Resolved configuration used to compose the application.
            domain: Optional domain registration replacing the default commondb domain.
            sorted_service_types: Optional service initialization order.
            role_generator_class: Optional class that derives roles and permissions.
            rbac_service_class: Optional RBAC service implementation.
            abac_service_class: Optional ABAC service implementation.
            user_manager_class: Optional user-manager implementation.
            model_class_map: Optional mappings to derived model classes.
            command_class_map: Optional mappings to derived command classes.
            policy_class_map: Optional mappings to derived policy classes.
            feature_flag_enum_classes: Enum classes whose members are valid
                `[feature_flags]` keys for this app; defaults to
                `(enum.FeatureFlag,)`.
            log_any: Whether any application logging is enabled.
            log_setup: Whether composition lifecycle events are logged.
            **kwargs: Additional options forwarded to application composition.

        Raises:
            ValueError: If setup logging is enabled while all logging is disabled.
            InitializationServiceError: If a configured value cannot be converted.
        """
        # Parse input
        if log_setup and not log_any:
            raise ValueError("log_setup can only be True if log_any is True")
        self._app_cfg = app_cfg
        self._cfg = app_cfg.cfg
        self._domain = domain or DOMAIN
        self._sorted_service_types = sorted_service_types or SORTED_SERVICE_TYPES
        self._role_generator_class = role_generator_class or RoleGenerator
        self._user_manager_class = user_manager_class or UserManager
        self._pdp_class = pdp_class or PolicyDecisionPoint
        self._model_class_map = model_class_map or {}
        self._command_class_map = command_class_map or {}
        self._policy_class_map = policy_class_map or {}
        self._feature_flag_enum_classes = feature_flag_enum_classes or (
            enum.FeatureFlag,
        )
        self._log_any = log_any
        self._log_setup = log_setup

        # Parse config to test presence of expected values and to convert any values as necessary, such as feature flags
        self._parse_config()

        # Derive some properties
        self._role_map = self._role_generator_class.get_role_map()
        self._role_set_map = self._role_generator_class.get_role_set_map()
        self._role_permissions_map = (
            self._role_generator_class.get_role_permissions_map()
        )

        # Compose application
        data = self.compose_application(**kwargs)
        self._app = cast(App, data["app"])
        self._services: dict[Enum, BaseService] = data["services"]
        self._repositories: dict[Enum, BaseRepository] = data["repositories"]
        self._registered_user_dependency: Callable = data["registered_user_dependency"]
        self._new_user_dependency: Callable = data["new_user_dependency"]
        self._idp_user_dependency: Callable = data["idp_user_dependency"]

    def compose_application(self, **kwargs: Any) -> dict[str, Any]:
        """Create the application, initialize services and repositories, and register policies.

        Composition returns the dependencies required by the API layer.

        Args:
            **kwargs: Additional options accepted by composed service constructors.

        Returns:
            Application, service, repository, and API dependency instances.

        Raises:
            Exception: Re-raises an error encountered while composing the application.
        """
        # Get loggers
        cfg = self._app_cfg.cfg
        setup_logger = self._app_cfg.setup_logger
        app_logger = self._app_cfg.app_logger
        service_logger = self._app_cfg.service_logger

        # Compose application
        try:
            if self._log_setup and setup_logger:
                self._setup_application_logging(setup_logger)

            # Initialize app
            cfg_dict = cast(dict[str, Any], cfg)
            app_impl = AppImplDetails(
                sorted_service_types=list(self._sorted_service_types),
                rbac_service_class=cfg.service["rbac"]["class"],
                abac_service_class=cfg.service["abac"]["class"],
                user_manager_class=self._user_manager_class,
                pdp_class=self._pdp_class,
                model_class_map=self._model_class_map,
                command_class_map=self._command_class_map,
                policy_class_map=self._policy_class_map,
                role_map=self._role_map,
                role_set_map=self._role_set_map,
                role_permissions_map=self._role_permissions_map,
            )
            _service_defaults = cast(
                dict[str, Any], cfg_dict["service"]["defaults"]["props"]
            )
            _app_cfg_section = cast(dict[str, Any], cfg_dict["app"])
            flag_by_value: dict[str, Enum] = {
                member.value: member
                for flag_enum_class in self._feature_flag_enum_classes
                for member in flag_enum_class
            }
            try:
                feature_flags = {
                    flag_by_value[key]: value
                    for key, value in cfg_dict.get("feature_flags", {}).items()
                }
            except KeyError as error:
                raise exc.InitializationServiceError(
                    "a83a2c1f",
                    f"Unrecognized key in [feature_flags] for app "
                    f"{self._app_cfg.app_name!r}: {error.args[0]!r}",
                ) from error
            app = App(
                name=self._app_cfg.app_name,
                domain=self._domain,
                cfg=self._app_cfg.cfg,
                impl=app_impl,
                logger=app_logger if self._log_setup else None,
                id_factory=_service_defaults["id_factory"],
                feature_flags=feature_flags,
            )
            ssl_context = create_ssl_context(
                host=_app_cfg_section["host"],
                ssl_cert_file=_app_cfg_section.get("ssl_cert_file"),
            )

            # Initialise services and where necessary repositories
            for service_type in self._sorted_service_types:
                self._init_service(
                    cfg,
                    setup_logger,
                    service_logger,
                    app_impl,
                    app,
                    ssl_context,
                    service_type,
                )

            # Get common services and types
            (
                system_service,
                auth_service,
                rbac_service,
                abac_service,
                organization_service,
            ) = self._get_services(app_impl)

            # Set up the Policy Decision Point (PDP)
            app.pdp = app_impl.pdp_class(abac_service)  # type: ignore[call-arg]

            # Set up roles
            role_permissions = cast(
                dict[
                    Hashable,
                    set[
                        fastapp.Permission
                        | tuple[type[fastapp.Command], fastapp.PermissionType]
                    ],
                ],
                app_impl.role_permissions_map,
            )
            rbac_service.register_roles(
                role_permissions,
                app_impl.role_map[enum.Role.ROOT],
            )

            # Create and set user generator, which can create new users under different scenarios
            # such as from claims, from invitation, and when matching root secret
            app_cfg_dict = cast(dict[str, Any], app.cfg)
            _auth_props = cast(dict[str, Any], app_cfg_dict["service"]["auth"]["props"])
            user_manager_class = cast(Any, self._user_manager_class)
            app.user_manager = user_manager_class(
                organization_service,
                rbac_service,
                root_cfg=_auth_props["root"],
                auto_created_user_cfg=_auth_props.get("auto_created_user"),
            )

            # Get current user and new user dependencies for injecting authentication in endpoints
            (
                registered_user_dependency,
                new_user_dependency,
                idp_user_dependency,
            ) = cast(
                tuple[
                    Callable[..., model.User],
                    Callable[..., model.User],
                    Callable[..., Any],
                ],
                auth_service.create_user_dependencies(),
            )
            app_impl.registered_user_dependency_or_none = registered_user_dependency
            app_impl.new_user_dependency_or_none = new_user_dependency
            app_impl.idp_user_dependency_or_none = idp_user_dependency

            # Register policies with app
            if self._log_setup and setup_logger:
                setup_logger.debug(
                    app.create_log_message("f329be4d", "Registering policies")
                )
            system_service.register_policies()
            rbac_service.register_policies()
            abac_service.register_policies()

            # Finalise process
            if self._log_setup and setup_logger:
                setup_logger.debug(
                    app.create_log_message("da172304", "Finished composing application")
                )

        except Exception as e:
            # Print error for deployment log, in regular log is not shown there
            traceback.print_exc()
            if self._log_setup and setup_logger:
                setup_logger.error(
                    App.create_static_log_message(
                        "db960800",
                        f"Error setting up application: {e}",
                    )
                )
            raise e

        return {
            "app": app,
            "services": app_impl.services,
            "repositories": app_impl.repositories,
            "registered_user_dependency": app_impl.registered_user_dependency,
            "new_user_dependency": app_impl.new_user_dependency,
            "idp_user_dependency": app_impl.idp_user_dependency,
        }

    def _get_services(
        self, app_impl: AppImplDetails
    ) -> tuple[
        BaseSystemService,
        BaseAuthService,
        BaseRbacService,
        BaseAbacService,
        BaseOrganizationService,
    ]:
        """Retrieve the core services from the application implementation details."""
        system_service_type = AppComposer._get_enum_from_list(
            self._sorted_service_types, "SYSTEM"
        )
        system_service = app_impl.services[system_service_type]
        assert isinstance(system_service, BaseSystemService)
        auth_service_type = AppComposer._get_enum_from_list(
            self._sorted_service_types, "AUTH"
        )
        auth_service = app_impl.services[auth_service_type]
        assert isinstance(auth_service, BaseAuthService)
        rbac_service_type = AppComposer._get_enum_from_list(
            self._sorted_service_types, "RBAC"
        )
        rbac_service = app_impl.services[rbac_service_type]
        assert isinstance(rbac_service, BaseRbacService)
        abac_service_type = AppComposer._get_enum_from_list(
            self._sorted_service_types, "ABAC"
        )
        abac_service = app_impl.services[abac_service_type]
        assert isinstance(abac_service, BaseAbacService)
        organization_service_type = AppComposer._get_enum_from_list(
            self._sorted_service_types, "ORGANIZATION"
        )
        organization_service = app_impl.services[organization_service_type]
        assert isinstance(organization_service, BaseOrganizationService)
        return (
            system_service,
            auth_service,
            rbac_service,
            abac_service,
            organization_service,
        )

    def _create_repository(
        self,
        repository_cfg: dict[str, Any],
        service_type: Enum,
        setup_logger: logging.Logger,
        app: App,
    ) -> tuple[BaseRepository, list[Any]]:
        """Create the configured repository and return its ordered entities."""
        repository_class: type[BaseRepository] = repository_cfg["class"]
        repository_props = repository_cfg.get("props", {})
        if isinstance(repository_cfg["type"], str):
            repository_type = enum.RepositoryType(repository_cfg["type"])
        else:
            repository_type = enum.RepositoryType(repository_cfg["type"].value)
        entities = app.domain.get_dag_sorted_entities(service_type=service_type)
        if self._log_setup and setup_logger:
            setup_logger.debug(
                app.create_log_message(
                    "db89f0a5",
                    f"Setting up {service_type.value} service with {repository_type.value} repository",
                )
            )
        # Inject a CommondbSAMapperFactory for SA-backed repositories so that
        # mapper update logic (created_at/modified_at protection, modified_by
        # stamping) lives in the db layer rather than in fastapp.
        factory_kwargs: dict[str, Any] = {}
        if issubclass(repository_class, SARepository):
            factory_kwargs["sa_mapper_factory"] = CommondbSAMapperFactory()
        # Create repository
        repository = repository_class.create_repository(
            entities=entities, **factory_kwargs, **repository_props
        )
        return repository, entities

    @staticmethod
    def _configure_dict_repository(
        repository: DictRepository, entities: list[Any]
    ) -> None:
        """Register modifiers and backfill timestamps for persisted dict models."""
        # Register a CommondbDictModelModifier for every model class that carries
        # RowMetadataMixin fields, mirroring what CommondbSAMapper does for SA.
        modifier = CommondbDictModelModifier()
        for entity in entities:
            if not entity.persistable:
                continue
            if not issubclass(entity.model_class, model.ModelNoId):
                continue
            repository.register_model_modifier(entity.model_class, modifier)
        # TODO: Check if this is correct or the data should be updated...
        # Backfill timestamps on objects loaded from demo pickle files.
        # Pkl demo data was serialized before the modifier existed, so
        # created_at / modified_at are None on all pre-loaded objects.
        # This runs for every DICT-backed service (omopdb, casedb,
        # seqdb, commondb) so all repositories are treated consistently.
        default_timestamp = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)
        for entity in entities:
            if not entity.persistable:
                continue
            if not issubclass(entity.model_class, model.ModelNoId):
                continue
            for stored_obj in repository.db.get(entity.model_class, {}).values():
                assert isinstance(stored_obj, model.ModelNoId)
                if stored_obj.modified_at is None:
                    stored_obj.modified_at = default_timestamp
                if stored_obj.created_at is None:
                    stored_obj.created_at = default_timestamp

    def _init_service(
        self,
        cfg: Dynaconf,
        setup_logger: logging.Logger,
        service_logger: logging.Logger,
        app_impl: AppImplDetails,
        app: App,
        ssl_context: Any,
        service_type: Enum,
    ) -> None:
        """Initialise a single service and its repository from configuration."""
        cfg_dict = cast(dict[str, Any], cfg)
        service_cfg = cast(dict[str, Any], cfg_dict["service"][service_type.value])
        service_class = service_cfg["class"]
        service_props = service_cfg["props"]
        repository_section = cast(dict[str, Any], cfg_dict["repository"])
        repository_cfg = repository_section.get(service_type.value)

        # Create repository if necessary
        curr_repository = None
        if repository_cfg:
            curr_repository, entities = self._create_repository(
                repository_cfg, service_type, setup_logger, app
            )
            if isinstance(curr_repository, DictRepository):
                self._configure_dict_repository(curr_repository, entities)
            # Add to overview of repositories
            app_impl.repositories[service_type] = curr_repository

            # Create service, injecting app, repository, logger and props
        curr_service: BaseService = service_class(
            app,
            service_type=service_type,
            repository=curr_repository,
            logger=service_logger,
            setup_logger=setup_logger if self._log_setup else None,
            name=service_type.value,
            ssl_context=ssl_context,
            **service_props,
        )
        # Add to overview of services
        app_impl.services[service_type] = curr_service

    def _setup_application_logging(self, setup_logger: logging.Logger) -> None:
        """Log the start of the application composition process."""
        setup_logger.debug(
            App.create_static_log_message("e8665136", "Starting composing application")
        )
        setup_logger.debug(
            App.create_static_log_message(
                "fb612692", "Initialising services and repositories"
            )
        )

    def _parse_config(self) -> None:
        """Validate configuration values and convert supported primitive types.

        This includes feature flags and configured authentication properties.

        Raises:
            InitializationServiceError: If a configured value has an unsupported or
                invalid type.
        """
        # TODO: expand with a framework for parsing and validating config values, potentially using Pydantic classes to define expected config structure and types, and to perform parsing and validation.
        cfg_content_types: list[tuple[Any, ...]] = [
            ("feature_flags", None, bool),  # All feature flags
            ("service", "auth", "props", "auto_create_new_users", bool),
            ("service", "auth", "props", "root_token_time_to_live", int),
            ("service", "auth", "props", "jwt_leeway_seconds", int),
        ]
        cfg = cast(dict[str, Any], self._app_cfg.cfg)
        # Convert boolean values
        for cfg_path in cfg_content_types:
            cfg_section = self._get_config_section(cfg, cfg_path)
            if cfg_section is None:
                continue
            self._parse_config_leafs(cfg_section, cfg_path)

    @staticmethod
    def _get_config_section(
        cfg: dict[str, Any], cfg_path: tuple[Any, ...]
    ) -> dict[str, Any] | None:
        """Traverse a configuration path and return its parent section."""
        # Traverse config path to get value
        cfg_section = cfg
        for ancestor_key in cfg_path[:-2]:
            if ancestor_key not in cfg_section:
                # Config path does not exist
                return None
            next_section = cfg_section[ancestor_key]
            if not isinstance(next_section, dict):
                # Config path does not exist
                return None
            cfg_section = cast(dict[str, Any], next_section)
        return cfg_section

    @staticmethod
    def _parse_config_leafs(
        cfg_section: dict[str, Any], cfg_path: tuple[Any, ...]
    ) -> None:
        """Validate and convert the configured leaf values at one path."""
        if cfg_path[-2] and cfg_path[-2] not in cfg_section:
            # Leaf key does not exist
            return
        # Check if value is of the correct type, and if not attempt to convert
        if cfg_path[-2] is None:
            # Special case: all leaf keys should have this content type
            leaf_dict: dict[str, Any] = dict(cfg_section)
        else:
            # Single leaf key with content type
            leaf_dict = {cfg_path[-2]: cfg_section[cfg_path[-2]]}
        for leaf_key, leaf_value in leaf_dict.items():
            is_valid, converted_value = AppComposer._verify_type(
                leaf_value, cfg_path[-1]
            )
            if not is_valid:
                raise exc.InitializationServiceError(
                    "d6c2c377",
                    f"Invalid value for config {'.'.join((str(x) for x in cfg_path + (leaf_key,)))}: expected type {cfg_path[-1].__name__}",
                )
            if converted_value != leaf_value:
                cfg_section[leaf_key] = converted_value

    @staticmethod
    def _verify_type(value: Any, content_type: type) -> Any:
        """Verify and optionally convert a value to the expected type.

        Args:
            value: Configuration value to verify or convert.
            content_type: Required primitive type.

        Returns:
            Tuple indicating validation success and the converted value.

        Raises:
            InitializationServiceError: If ``content_type`` is unsupported.
        """
        if isinstance(value, content_type):
            return True, value
        if value is None:
            # Skip None as the value may be optional
            return True, value
        if content_type is bool:
            is_bool, converted_value = AppComposer.convert_to_bool(value)
            return is_bool, converted_value
        elif content_type is int:
            int_value = int(value)
            return True, int_value
        raise exc.InitializationServiceError(
            "85715da3", f"Unsupported content type {content_type} for config parsing"
        )

    @staticmethod
    def _get_enum_from_list(enums: Iterable[Enum], name: str) -> Enum:
        """Return an enum member with the requested name.

        Args:
            enums: Enum members to search.
            name: Member name to match.

        Returns:
            Matching enum member.

        Raises:
            ValueError: If no member has the requested name.
        """
        for enum_item in enums:
            if enum_item.name == name:
                return enum_item
        raise ValueError(f"Enum with name {name} not found")

    @staticmethod
    def convert_to_bool(value: Any) -> tuple[bool, bool]:
        """Convert a value to boolean when possible.

        Delegates to `gen_epix.commondb.config.cfg.convert_to_bool`, which the
        config validators also use, so both accept the same values.

        Returns a tuple of ``(success, converted_value)``.
        """
        if isinstance(value, bool):
            return True, value
        if isinstance(value, str):
            if value.lower() in {"true", "1"}:
                return True, True
            elif value.lower() in {"false", "0"}:
                return True, False
        return False, False


class NoAppComposer(AppComposer):
    """Encapsulates composition for an app that rejects all commands.

    This can be useful for testing or scenarios where command execution should be
    explicitly blocked.
    """

    def compose_application(self, **kwargs: Any) -> dict[str, Any]:
        """Create the application, and set all handlers to raise exceptions.

        Composition returns the dependencies required by the API layer.

        Args:
            **kwargs: Additional options accepted by composed service constructors.

        Returns:
            Application, service, repository, and API dependency instances (empty
            or returning None to maintain interface consistency).

        Raises:
            Exception: Re-raises an error encountered while composing the application.
        """
        # Get loggers
        setup_logger = self._app_cfg.setup_logger
        app_logger = self._app_cfg.app_logger

        # Compose application
        try:
            if self._log_setup and setup_logger:
                self._setup_application_logging(setup_logger)

            # Initialize app
            app = App(
                name=self._app_cfg.app_name,
                domain=self._domain,
                cfg=self._app_cfg.cfg,
                logger=app_logger if self._log_setup else None,
            )

            # Register all commands with app with a handler that raises an exception
            if self._log_setup and setup_logger:
                setup_logger.debug(
                    app.create_log_message(
                        "508a5be8",
                        "Registering commands with exception-raising handlers",
                    )
                )

            def exception_raising_handler(cmd: fastapp.Command) -> None:
                raise exc.ServiceUnavailableError(
                    "6b6daeec", "No App available for handling commands"
                )

            for command_class in self._domain.get_commands(include_crud=True):
                app.register_handler(
                    command_class,
                    exception_raising_handler,
                )

            # Finalise process
            if self._log_setup and setup_logger:
                setup_logger.debug(
                    app.create_log_message("cdcdbbd1", "Finished composing application")
                )

        except Exception as e:
            # Print error for deployment log, in regular log is not shown there
            traceback.print_exc()
            if self._log_setup and setup_logger:
                setup_logger.error(
                    App.create_static_log_message(
                        "41afabe5",
                        f"Error setting up application: {e}",
                    )
                )
            raise e

        return {
            "app": app,
            "services": {},
            "repositories": {},
            "registered_user_dependency": lambda x: None,
            "new_user_dependency": lambda x: None,
            "idp_user_dependency": lambda x: None,
        }

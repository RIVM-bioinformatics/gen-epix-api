"""Tests for CommonDB unit config test_commondb_unit_config_cfg."""

import importlib
import json
import logging
import os
import tempfile
import textwrap
import tomllib
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, cast

import pytest
from dynaconf.validator import ValidationError

from gen_epix.commondb.config.cfg import AppCfg, BaseAppCfg
from gen_epix.commondb.domain import command as commondb_command
from gen_epix.commondb.domain import model as commondb_model
from gen_epix.commondb.domain.enum import (
    AppType,
    DevIdpConfig,
    DevRepositoryConfig,
    RepositoryType,
    ServiceType,
)
from gen_epix.commondb.domain.enum import FeatureFlag as CommonFeatureFlag
from gen_epix.commondb.domain.service import BaseAuthService
from gen_epix.commondb.domain.util import get_app_cfg_class, set_env_variables
from gen_epix.commondb.env import AppComposer
from gen_epix.commondb.services.organization import OrganizationService
from gen_epix.fastapp import CrudOperation, exc
from gen_epix.fastapp.enum import FeatureFlag as FastappFeatureFlag

_REPO_ROOT = Path(__file__).parents[4]
_APP_IMPORT_SPECS = {
    app_name: {"default_auto_create_new_users": False}
    for app_name in ("CASEDB", "COMMONDB", "SEQDB", "OMOPDB")
}
_TEST_CFG_DIR = _REPO_ROOT / "gen_epix" / "commondb" / "config" / "test"
_TEST_CFG_FILES = {
    "EMPTY_DB_DICT": [_TEST_CFG_DIR / "empty_db_dict.toml"],
    "EMPTY_DB_SQLITE_INMEM": [_TEST_CFG_DIR / "empty_db_sqlite_inmem.toml"],
}


def _get_service_type_enum(app_name: str) -> Any:
    """Return the app-specific ServiceType enum."""
    return importlib.import_module(
        f"gen_epix.{app_name.lower()}.domain.enum"
    ).ServiceType


def _build_app_cfg_for(
    app_name: str, settings_files: list[Path] | None = None
) -> BaseAppCfg:
    """Construct the app-specific config from the current environment variables."""
    enum_module = importlib.import_module(f"gen_epix.{app_name.lower()}.domain.enum")
    return get_app_cfg_class(app_name)(
        app_name,
        enum_module.ServiceType,
        enum_module.RepositoryType,
        settings_files=(
            [str(path.resolve()) for path in settings_files] if settings_files else None
        ),
        log_any=False,
    )


def _compose_app(
    app_name: str,
    extra_settings_files: list[Path] | None = None,
    settings_files: list[Path] | None = None,
    repository_config: DevRepositoryConfig = DevRepositoryConfig.DICT_EMPTY,
    repository_dir: Path | None = None,
) -> tuple[BaseAppCfg, AppComposer]:
    """Construct an app config and compose the app.

    For a file-based repository such as SA_SQLITE_EMPTY, pass repository_dir:
    the repository files are copied there first, so the tracked files under
    data/ are never written. For CASEDB, the embedded seqdb app's files are
    copied as well.
    """
    if settings_files is None:
        set_env_variables(
            AppType[app_name],
            DevIdpConfig.NONE,
            repository_config,
            extra_settings_files=extra_settings_files,
        )
    for log_app in AppType:
        os.environ[f"{log_app.name}_LOG_LEVEL"] = "WARNING"

    app_cfg = _build_app_cfg_for(app_name, settings_files)
    if repository_dir is not None:
        if app_name == "CASEDB":
            seqdb_cfg = _build_app_cfg_for("SEQDB")
            app_cfg.cfg["service"]["seqdb"]["props"]["local_client"]["app_cfg"] = (
                seqdb_cfg
            )
            seqdb_cfg.copy_repository_files(repository_dir)
        app_cfg.copy_repository_files(repository_dir)
    app_composer_module = importlib.import_module(f"gen_epix.{app_name.lower()}.env")
    app_composer: AppComposer = app_composer_module.AppComposer(app_cfg)
    return app_cfg, app_composer


def _read_config(
    app_name: str,
    extra_settings_files: list[Path] | None = None,
    settings_files: list[Path] | None = None,
) -> dict:
    """Construct and compose an app config, returning key config/service values."""
    app_cfg, app_composer = _compose_app(
        app_name,
        extra_settings_files=extra_settings_files,
        settings_files=settings_files,
    )

    service_type_enum = _get_service_type_enum(app_name)
    app = app_composer.app
    auth_service: BaseAuthService = app_composer.services[  # type: ignore[assignment]
        service_type_enum.AUTH
    ]
    organization_service_any = cast(
        Any, app_composer.services[service_type_enum.ORGANIZATION]
    )
    cfg = cast(dict[str, Any], app_cfg.cfg)
    auth_props = cast(dict[str, Any], cfg["service"]["auth"]["props"])
    auth_service_any = cast(Any, auth_service)

    return {
        "cfg_organization_props": cfg["service"]["organization"].get("props"),
        "service_user_invitation_time_to_live": (
            organization_service_any._user_invitation_time_to_live
        ),
        "service_open_user_invitation_time_to_live": (
            organization_service_any._open_user_invitation_time_to_live
        ),
        "app_cfg_type": type(app_cfg).__name__,
        "app_composer_type": type(app_composer).__name__,
        "cfg_auto_create_new_users": auth_props["auto_create_new_users"],
        "cfg_root_token_time_to_live": auth_props["root_token_time_to_live"],
        "cfg_jwt_leeway_seconds": auth_props["jwt_leeway_seconds"],
        "feature_flag_auto_create_new_users": app.get_feature_flag(
            FastappFeatureFlag.AUTO_CREATE_NEW_USERS
        ),
        "feature_flag_update_own_organization": app.get_feature_flag(
            CommonFeatureFlag.UPDATE_OWN_ORGANIZATION
        ),
        "service_root_token_time_to_live": auth_service_any._root_token_time_to_live,
        "service_jwt_leeway_seconds": auth_service_any._jwt_leeway_seconds,
        "service_idp_client_count": len(auth_service_any.idp_clients),
        "http_header": {
            block: dict(headers) for block, headers in cfg["api"]["http_header"].items()
        },
    }


@pytest.fixture(name="override_tmp_dir")
def _override_tmp_dir_fixture() -> Iterator[Path]:
    """Provide the override tmp dir fixture."""
    parent_dir = _REPO_ROOT / "test" / "output" / __name__
    parent_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent_dir) as tmp_dir:
        yield Path(tmp_dir)


def _write_string_auth_override_file(override_tmp_dir: Path, app_name: str) -> Path:
    override_path = override_tmp_dir / f"{app_name.lower()}.toml"
    override_path.write_text(
        textwrap.dedent("""\
            [service.auth.props]
            auto_create_new_users = "0"
            root_token_time_to_live = "900"
            jwt_leeway_seconds = "30"
            """),
        encoding="utf-8",
    )
    return override_path


def _assert_default_import_payload(
    payload: dict, app_name: str, *, defaults_applied: bool = True
) -> None:
    """Assert the default payload values.

    Set defaults_applied to False for explicit settings_files mode, where the
    built-in defaults are not loaded; the organization invitation lifetimes are
    then not in the config and are checked by the caller.
    """
    if defaults_applied:
        assert payload["cfg_organization_props"] == {
            "user_invitation_time_to_live": 604800,
            "open_user_invitation_time_to_live": 259200,
        }
        assert payload["service_user_invitation_time_to_live"] == 604800
        assert payload["service_open_user_invitation_time_to_live"] == 259200
    spec = _APP_IMPORT_SPECS[app_name]
    assert payload["app_cfg_type"] == get_app_cfg_class(app_name).__name__
    assert payload["app_composer_type"] == "AppComposer"
    assert payload["cfg_auto_create_new_users"] is spec["default_auto_create_new_users"]
    assert payload["cfg_root_token_time_to_live"] == 0
    assert payload["cfg_jwt_leeway_seconds"] == 0
    assert payload["service_jwt_leeway_seconds"] == 0
    assert (
        payload["feature_flag_auto_create_new_users"]
        is spec["default_auto_create_new_users"]
    )
    assert payload["feature_flag_update_own_organization"] is False
    assert (
        payload["service_root_token_time_to_live"]
        == payload["cfg_root_token_time_to_live"]
    )
    assert payload["service_idp_client_count"] == 0


def _assert_string_override_payload(payload: dict, app_name: str) -> None:
    assert payload["app_cfg_type"] == get_app_cfg_class(app_name).__name__
    assert payload["app_composer_type"] == "AppComposer"
    assert payload["cfg_auto_create_new_users"] is False
    assert payload["cfg_root_token_time_to_live"] == 900
    assert payload["feature_flag_auto_create_new_users"] is False
    assert payload["feature_flag_update_own_organization"] is False
    assert payload["service_root_token_time_to_live"] == 900
    assert payload["cfg_jwt_leeway_seconds"] == 30
    assert payload["service_jwt_leeway_seconds"] == 30
    assert payload["service_idp_client_count"] == 0


def _write_override_file(override_tmp_dir: Path, name: str, content: str) -> Path:
    override_path = override_tmp_dir / name
    override_path.write_text(textwrap.dedent(content), encoding="utf-8")
    return override_path


_EXPORTABLE_TOP_LEVEL_KEYS = (
    "app",
    "api",
    "log",
    "service",
    "repository",
    "feature_flags",
)


def _build_app_cfg(*, setup_logger_level: str | int | None = None) -> AppCfg:
    set_env_variables(
        AppType.COMMONDB, DevIdpConfig.NONE, DevRepositoryConfig.DICT_EMPTY
    )
    os.environ["COMMONDB_LOG_LEVEL"] = "WARNING"
    return AppCfg(
        "COMMONDB",
        ServiceType,
        RepositoryType,
        log_any=False,
        setup_logger_level=setup_logger_level,
    )


def _build_repository_file_cfg(
    service_type: ServiceType, file_path: Path | None
) -> AppCfg:
    props: dict[str, str] = {}
    if file_path is not None:
        props["file"] = str(file_path)
    app_cfg = AppCfg.__new__(AppCfg)
    app_cfg._service_type_enum = ServiceType
    app_cfg._cfg = {"repository": {service_type.value.lower(): {"props": props}}}
    return app_cfg


class _DummyHandler:
    def __init__(self, level: int = logging.INFO) -> None:
        self.level = level

    def setLevel(self, level: int | str) -> None:
        """Support setLevel in the test suite."""
        self.level = level


class _DummyLogger:
    def __init__(self, name: str, handlers: list[_DummyHandler] | None = None) -> None:
        self.name = name
        self.level: int | str | None = None
        self.handlers: list[_DummyHandler] = handlers or [_DummyHandler()]
        self.messages: list[tuple[str, str]] = []

    def setLevel(self, level: int | str) -> None:
        """Support setLevel in the test suite."""
        self.level = level

    def debug(self, msg: str) -> None:
        """Support debug in the test suite."""
        self.messages.append(("DEBUG", msg))

    def info(self, msg: str) -> None:
        """Support info in the test suite."""
        self.messages.append(("INFO", msg))


def _build_test_fixture(
    *, shared_handler: bool, log_setup: bool
) -> tuple[AppCfg, dict[str, _DummyLogger], _DummyHandler]:
    """Create an AppCfg test instance with controllable dummy loggers and handlers."""
    app_cfg = AppCfg.__new__(AppCfg)
    app_cfg._log_any = True
    app_cfg._envvar_prefix = "CASEDB_"
    app_cfg._logger_prefix = "casedb"
    app_cfg._log_level_envvar = "LOG_LEVEL"
    app_cfg._log_setup = log_setup
    app_cfg._cfg = {"log": {"level": "INFO"}}
    app_cfg._logging_config_yaml = {
        "loggers": {
            "casedb.setup": {"level": "INFO"},
            "casedb.service": {"level": "INFO"},
            "casedb.app": {"level": "INFO"},
            "casedb.api": {"level": "INFO"},
            "casedb.external": {"level": "INFO"},
            "sqlalchemy.engine": {"level": "WARNING"},
            "sqlalchemy.pool": {"level": "WARNING"},
            "httpx": {"level": "INFO"},
            "asyncio": {"level": "WARNING"},
            "uvicorn.error": {"level": "INFO"},
        }
    }
    handler = _DummyHandler()
    logger_map: dict[str, _DummyLogger] = {}
    for logger_name in app_cfg._logging_config_yaml["loggers"]:
        handlers = [handler] if shared_handler else [_DummyHandler()]
        logger_map[logger_name] = _DummyLogger(logger_name, handlers=handlers)

    app_cfg._setup_logger = logger_map["casedb.setup"]
    app_cfg._service_logger = logger_map["casedb.service"]
    app_cfg._app_logger = logger_map["casedb.app"]
    app_cfg._api_logger = logger_map["casedb.api"]

    return app_cfg, logger_map, handler


def _patch_logging_get_logger(
    monkeypatch: pytest.MonkeyPatch, logger_map: dict[str, _DummyLogger]
) -> None:
    """Patch logging.getLogger so tests can inspect logger state deterministically."""
    original_get_logger = logging.getLogger

    def _get_logger(name: str | None = None):  # type: ignore[no-untyped-def]
        if name is None:
            return original_get_logger()
        return logger_map[name]

    monkeypatch.setattr(logging, "getLogger", _get_logger)


def _patch_runtime_logger_dict(
    monkeypatch: pytest.MonkeyPatch, names: list[str] | None = None
) -> None:
    """Patch runtime logger registry with synthetic logger names for descendant tests."""
    logger_names = names or []
    monkeypatch.setattr(
        logging.root.manager,
        "loggerDict",
        {name: object() for name in logger_names},
    )


def _extract_diagnostic_payload(logger: _DummyLogger) -> dict:
    """Return the latest APPLIED_LOG_LEVEL diagnostic payload from a dummy logger."""
    for level, msg in reversed(logger.messages):
        if level != "INFO":
            continue
        payload = json.loads(msg)
        if payload.get("msg") == "APPLIED_LOG_LEVEL":
            return payload
    raise AssertionError("Missing APPLIED_LOG_LEVEL diagnostic payload")


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_mirrors_override_into_raw_cfg_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """to_dict(resolved=False)/to_toml() read _raw_cfg_snapshot, captured once in

    _init_load_settings before set_log_level's <APP>_LOG_LEVEL override is
    applied to the live _cfg — set_log_level must mirror that override into
    the snapshot too, or the pre-validation export silently disagrees with
    the live config's actual log level."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=False)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    app_cfg._raw_cfg_snapshot = {"log": {"level": "INFO"}}
    monkeypatch.setenv("CASEDB_LOG_LEVEL", "WARNING")

    app_cfg.set_log_level()

    assert app_cfg._cfg["log"]["level"] == "WARNING"
    assert app_cfg._raw_cfg_snapshot["log"]["level"] == "WARNING"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_without_raw_cfg_snapshot_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first set_log_level call in __init__ runs before _raw_cfg_snapshot

    exists at all; set_log_level must tolerate that, not assume it's set."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=False)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    assert not hasattr(app_cfg, "_raw_cfg_snapshot")

    app_cfg.set_log_level("DEBUG")  # must not raise

    assert app_cfg._cfg["log"]["level"] == "DEBUG"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_preserves_pinned_third_party_loggers_without_handler_overwrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level preserves pinned third party
    loggers without handler overwrite."""
    app_cfg, logger_map, shared_handler = _build_test_fixture(
        shared_handler=True, log_setup=False
    )
    logger_map["sqlalchemy.engine.Engine"] = _DummyLogger("sqlalchemy.engine.Engine")
    logger_map["sqlalchemy.pool.impl.QueuePool"] = _DummyLogger(
        "sqlalchemy.pool.impl.QueuePool"
    )
    _patch_logging_get_logger(monkeypatch, logger_map)
    monkeypatch.setattr(
        logging.root.manager,
        "loggerDict",
        {
            "sqlalchemy.engine.Engine": object(),
            "sqlalchemy.pool.impl.QueuePool": object(),
        },
    )

    app_cfg.set_log_level("DEBUG")

    assert app_cfg._cfg["log"]["level"] == "DEBUG"
    assert shared_handler.level == logging.NOTSET
    assert logger_map["casedb.setup"].level == "INFO"
    assert logger_map["casedb.service"].level == "INFO"
    assert logger_map["casedb.app"].level == "INFO"
    assert logger_map["casedb.api"].level == "INFO"
    assert logger_map["casedb.external"].level == "INFO"
    assert logger_map["sqlalchemy.engine"].level == "WARNING"
    assert logger_map["sqlalchemy.pool"].level == "WARNING"
    assert logger_map["sqlalchemy.engine.Engine"].level == "WARNING"
    assert logger_map["sqlalchemy.pool.impl.QueuePool"].level == "WARNING"
    assert logger_map["httpx"].level == "INFO"
    assert logger_map["asyncio"].level == "WARNING"
    assert logger_map["uvicorn.error"].level == "DEBUG"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_diagnostic_precedence_arg_over_env_and_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level diagnostic precedence arg over env
    and settings."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=True)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    monkeypatch.setenv("CASEDB_LOG_LEVEL", "WARNING")

    app_cfg.set_log_level("ERROR")

    diagnostic = _extract_diagnostic_payload(logger_map["casedb.setup"])
    assert app_cfg._cfg["log"]["level"] == "ERROR"
    assert diagnostic["resolved_level"] == "ERROR"
    assert diagnostic["source"] == "arg"
    assert diagnostic["env_var_name"] == "CASEDB_LOG_LEVEL"
    assert diagnostic["env_var_value"] == "WARNING"
    assert diagnostic["settings_value"] == "INFO"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_diagnostic_precedence_env_over_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level diagnostic precedence env over
    settings."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=True)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    monkeypatch.setenv("CASEDB_LOG_LEVEL", "WARNING")

    app_cfg.set_log_level()

    diagnostic = _extract_diagnostic_payload(logger_map["casedb.setup"])
    assert app_cfg._cfg["log"]["level"] == "WARNING"
    assert diagnostic["resolved_level"] == "WARNING"
    assert diagnostic["source"] == "env"
    assert diagnostic["env_var_name"] == "CASEDB_LOG_LEVEL"
    assert diagnostic["env_var_value"] == "WARNING"
    assert diagnostic["settings_value"] == "INFO"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_diagnostic_precedence_settings_when_env_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level diagnostic precedence settings when
    env absent."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=True)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    monkeypatch.delenv("CASEDB_LOG_LEVEL", raising=False)

    app_cfg.set_log_level()

    diagnostic = _extract_diagnostic_payload(logger_map["casedb.setup"])
    assert app_cfg._cfg["log"]["level"] == "INFO"
    assert diagnostic["resolved_level"] == "INFO"
    assert diagnostic["source"] == "settings"
    assert diagnostic["env_var_name"] == "CASEDB_LOG_LEVEL"
    assert diagnostic["env_var_value"] is None
    assert diagnostic["settings_value"] == "INFO"


def test_to_dict_unresolved_contains_known_top_level_keys() -> None:
    """Verify expected behavior for to dict unresolved contains known top level keys."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=False)

    assert set(payload.keys()) == set(_EXPORTABLE_TOP_LEVEL_KEYS)
    assert payload["app"]["port"] == 8010
    assert payload["repository"]["defaults"]["type"] == "DICT"


def test_to_dict_unresolved_values_are_plain_strings_not_resolved_objects() -> None:
    """Verify expected behavior for to dict unresolved values are plain strings not
    resolved objects."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=False)

    auth_entry = cast(dict[str, Any], payload["service"]["auth"])
    assert isinstance(auth_entry["module"], str)
    assert "class" not in auth_entry


def test_to_dict_resolved_stringifies_non_serializable_values() -> None:
    """Verify expected behavior for to dict resolved stringifies non serializable
    values."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=True)

    auth_entry = cast(dict[str, Any], payload["service"]["auth"])
    assert isinstance(auth_entry["class"], str)
    assert "AuthService" in auth_entry["class"]


def test_to_toml_round_trips_via_tomllib(tmp_path: Path) -> None:
    """Verify expected behavior for to toml round trips via tomllib."""
    app_cfg = _build_app_cfg()
    out_path = tmp_path / "exported.toml"

    text = app_cfg.to_toml(path=out_path, resolved=False)

    assert out_path.is_file()
    written = tomllib.loads(out_path.read_text(encoding="utf-8"))
    parsed = tomllib.loads(text)
    assert written == parsed
    assert parsed["app"]["port"] == 8010


def test_to_toml_without_path_returns_text_only() -> None:
    """Verify expected behavior for to toml without path returns text only."""
    app_cfg = _build_app_cfg()

    text = app_cfg.to_toml()

    assert tomllib.loads(text)["app"]["port"] == 8010


@pytest.mark.parametrize("resolved", [True, False])
def test_to_dict_filters_to_known_keys_only(resolved: bool) -> None:
    """Verify expected behavior for to dict filters to known keys only."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=resolved)

    assert set(payload.keys()) <= set(_EXPORTABLE_TOP_LEVEL_KEYS)


def test_to_dict_default_does_not_redact_credentials() -> None:
    """Verify expected behavior for to dict default does not redact credentials."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=False)

    props = payload["repository"]["defaults"]["props"]
    assert props["uid"] == "sa"
    assert props["pwd"] == "Your_password123"
    assert "Your_password123" in props["connection_string"]


def test_to_dict_redact_true_scrubs_credentials() -> None:
    """Verify expected behavior for to dict redact true scrubs credentials."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=False, redact=True)

    props = payload["repository"]["defaults"]["props"]
    assert props["uid"] == "[REDACTED]"
    assert props["pwd"] == "[REDACTED]"
    assert "Your_password123" not in props["connection_string"]
    assert props["driver"] == "ODBC Driver 18 for SQL Server"


def test_to_toml_redact_true_scrubs_credentials() -> None:
    """Verify expected behavior for to toml redact true scrubs credentials."""
    app_cfg = _build_app_cfg()

    text = app_cfg.to_toml(redact=True)

    assert "Your_password123" not in text
    assert '"[REDACTED]"' in text or "'[REDACTED]'" in text


def test_to_dict_top_level_keys_match_source_file_casing() -> None:
    """Verify expected behavior for to dict top level keys match source file casing."""
    app_cfg = _build_app_cfg()

    payload = app_cfg.to_dict(resolved=False)

    assert all(key == key.lower() for key in payload)


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_casedb_read_config_defaults() -> None:
    """Verify expected behavior for casedb read config defaults."""
    _assert_default_import_payload(_read_config("CASEDB"), "CASEDB")


@pytest.mark.scenario_ids("TC-CFG-01-01")
@pytest.mark.parametrize(
    "settings_file_key", ["EMPTY_DB_DICT", "EMPTY_DB_SQLITE_INMEM"]
)
def test_commondb_read_config_with_constructor_settings_files(
    settings_file_key: str,
) -> None:
    """Verify expected behavior for commondb read config with constructor settings
    files."""
    payload = _read_config(
        "COMMONDB", settings_files=_TEST_CFG_FILES[settings_file_key]
    )
    _assert_default_import_payload(payload, "COMMONDB", defaults_applied=False)
    # The settings file has no organization props, so the constructor fallback applies
    organization_props = payload["cfg_organization_props"] or {}
    assert "user_invitation_time_to_live" not in organization_props
    assert "open_user_invitation_time_to_live" not in organization_props
    assert (
        payload["service_user_invitation_time_to_live"]
        == OrganizationService.DEFAULT_USER_INVITATION_TIME_TO_LIVE
    )
    assert (
        payload["service_open_user_invitation_time_to_live"]
        == OrganizationService.DEFAULT_OPEN_USER_INVITATION_TIME_TO_LIVE
    )


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_casedb_read_config_string_auth_overrides(override_tmp_dir: Path) -> None:
    """Verify expected behavior for casedb read config string auth overrides."""
    override_file = _write_string_auth_override_file(override_tmp_dir, "CASEDB")
    _assert_string_override_payload(
        _read_config("CASEDB", extra_settings_files=[override_file]), "CASEDB"
    )


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_seqdb_read_config_defaults() -> None:
    """Verify expected behavior for seqdb read config defaults."""
    _assert_default_import_payload(_read_config("SEQDB"), "SEQDB")


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_seqdb_read_config_string_auth_overrides(override_tmp_dir: Path) -> None:
    """Verify expected behavior for seqdb read config string auth overrides."""
    override_file = _write_string_auth_override_file(override_tmp_dir, "SEQDB")
    _assert_string_override_payload(
        _read_config("SEQDB", extra_settings_files=[override_file]), "SEQDB"
    )


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_omopdb_read_config_defaults() -> None:
    """Verify expected behavior for omopdb read config defaults."""
    _assert_default_import_payload(_read_config("OMOPDB"), "OMOPDB")


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_omopdb_read_config_string_auth_overrides(override_tmp_dir: Path) -> None:
    """Verify expected behavior for omopdb read config string auth overrides."""
    override_file = _write_string_auth_override_file(override_tmp_dir, "OMOPDB")
    _assert_string_override_payload(
        _read_config("OMOPDB", extra_settings_files=[override_file]), "OMOPDB"
    )


def _issue_invitation_expiry(
    app_composer: AppComposer, app_name: str, key: str | None
) -> tuple[datetime, datetime, datetime]:
    """Issue an invitation through the composed organization service.

    Creates an organization and an inviting admin in the repository, invites a
    user with the given key, and reads the stored invitation back.

    Returns:
        The time before the call, the time after the call, and the stored
        expires_at as a timezone-aware datetime.
    """
    organization_service = cast(
        Any, app_composer.services[_get_service_type_enum(app_name).ORGANIZATION]
    )
    app_impl = app_composer.app.impl
    organization_class = app_impl.get_mapped_class(commondb_model.Organization)
    invite_user_command_class = app_impl.get_mapped_class(
        commondb_command.InviteUserCommand
    )
    repository = organization_service.repository

    # Create the organization and the inviting admin
    organization_id = organization_service.generate_id()
    organization = organization_class(
        id=organization_id,
        code=f"INVORG-{organization_id}",
        name=f"Invitation org {organization_id}",
    )
    with repository.uow() as uow:
        repository.crud(
            uow, None, organization_class, CrudOperation.CREATE_ONE, objs=organization
        )
    inviter = organization_service.user_class(
        id=organization_service.generate_id(),
        key=f"inviter-{organization.id}@example.org",
        roles={f"{app_name}_ORG_ADMIN"},
        organization_id=organization.id,
    )
    with repository.uow() as uow:
        repository.crud(
            uow,
            None,
            organization_service.user_class,
            CrudOperation.CREATE_ONE,
            objs=inviter,
        )

    # Invite and read the stored invitation back
    before = datetime.now(timezone.utc)
    invitation = organization_service.invite_user(
        invite_user_command_class(
            user=inviter,
            key=key,
            roles={f"{app_name}_ORG_USER"},
            organization_id=organization.id,
        )
    )
    after = datetime.now(timezone.utc)
    with repository.uow() as uow:
        stored_invitation = repository.crud(
            uow,
            None,
            organization_service.user_invitation_class,
            CrudOperation.READ_ONE,
            obj_ids=invitation.id,
        )
    expires_at = stored_invitation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return before, after, expires_at


def _assert_stored_invitation_lifetimes(
    app_composer: AppComposer, app_name: str, keyed_ttl: int, open_ttl: int
) -> None:
    """Assert the stored expires_at of a keyed and an open invitation."""
    for key, ttl in (("invitee@example.org", keyed_ttl), (None, open_ttl)):
        before, after, expires_at = _issue_invitation_expiry(
            app_composer, app_name, key
        )
        lifetime = timedelta(seconds=ttl)
        assert before + lifetime <= expires_at <= after + lifetime, key


_STORAGE_REPOSITORY_CONFIGS = pytest.mark.parametrize(
    "repository_config",
    [DevRepositoryConfig.DICT_EMPTY, DevRepositoryConfig.SA_SQLITE_EMPTY],
    ids=lambda x: x.value,
)


def _get_repository_dir(
    repository_config: DevRepositoryConfig, tmp_path: Path
) -> Path | None:
    """Return a copy target for file-based repositories, None for DICT."""
    if repository_config == DevRepositoryConfig.DICT_EMPTY:
        return None
    return tmp_path


def _assert_organization_repository_backend(
    app_composer: AppComposer, repository_config: DevRepositoryConfig
) -> None:
    """Assert that the organization service uses the requested repository backend."""
    repository = cast(
        Any, app_composer.services[_get_service_type_enum("CASEDB").ORGANIZATION]
    ).repository
    expected = (
        "SA" if repository_config == DevRepositoryConfig.SA_SQLITE_EMPTY else "Dict"
    )
    assert f"Organization{expected}Repository" == type(repository).__name__


@pytest.mark.scenario_ids("TC-CFG-01-01")
@_STORAGE_REPOSITORY_CONFIGS
def test_casedb_organization_invitation_lifetimes_from_settings_file(
    override_tmp_dir: Path, tmp_path: Path, repository_config: DevRepositoryConfig
) -> None:
    """Verify expected behavior for casedb organization invitation lifetimes from
    settings file."""
    override_file = _write_override_file(
        override_tmp_dir,
        "invitation_lifetimes.toml",
        """\
        [service.organization.props]
        user_invitation_time_to_live = "172800"
        open_user_invitation_time_to_live = "129600"
        """,
    )
    _, app_composer = _compose_app(
        "CASEDB",
        extra_settings_files=[override_file],
        repository_config=repository_config,
        repository_dir=_get_repository_dir(repository_config, tmp_path),
    )

    _assert_organization_repository_backend(app_composer, repository_config)
    _assert_stored_invitation_lifetimes(app_composer, "CASEDB", 172800, 129600)


@pytest.mark.scenario_ids("TC-CFG-01-01")
@_STORAGE_REPOSITORY_CONFIGS
def test_casedb_organization_invitation_lifetimes_from_env_vars(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    repository_config: DevRepositoryConfig,
) -> None:
    """Verify expected behavior for casedb organization invitation lifetimes from env
    vars."""
    monkeypatch.setenv(
        "CASEDB_SERVICE__ORGANIZATION__PROPS__USER_INVITATION_TIME_TO_LIVE", "216000"
    )
    monkeypatch.setenv(
        "CASEDB_SERVICE__ORGANIZATION__PROPS__OPEN_USER_INVITATION_TIME_TO_LIVE",
        "64800",
    )
    _, app_composer = _compose_app(
        "CASEDB",
        repository_config=repository_config,
        repository_dir=_get_repository_dir(repository_config, tmp_path),
    )
    _assert_organization_repository_backend(app_composer, repository_config)
    organization_service = cast(
        Any, app_composer.services[_get_service_type_enum("CASEDB").ORGANIZATION]
    )

    assert organization_service._user_invitation_time_to_live == 216000
    assert organization_service._open_user_invitation_time_to_live == 64800
    _assert_stored_invitation_lifetimes(app_composer, "CASEDB", 216000, 64800)


@pytest.mark.scenario_ids("TC-CFG-01-01")
@pytest.mark.parametrize("raw_value", ["1.5", "abc", "0", "true"])
def test_casedb_organization_invitation_lifetime_env_var_rejects_invalid_value(
    monkeypatch: pytest.MonkeyPatch, raw_value: str
) -> None:
    """Verify expected behavior for casedb organization invitation lifetime env var
    rejects invalid value."""
    monkeypatch.setenv(
        "CASEDB_SERVICE__ORGANIZATION__PROPS__OPEN_USER_INVITATION_TIME_TO_LIVE",
        raw_value,
    )
    with pytest.raises(
        exc.InitializationServiceError, match="open_user_invitation_time_to_live"
    ):
        _compose_app("CASEDB")


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_read_config_rejects_unknown_id_factory(override_tmp_dir: Path) -> None:
    """Verify expected behavior for read config rejects unknown id factory."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bad_id_factory.toml",
        """\
        [service.defaults.props]
        id_factory = "NOT_A_FACTORY"
        """,
    )
    with pytest.raises(ValidationError):
        _read_config("CASEDB", extra_settings_files=[override_file])


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_read_config_rejects_unresolvable_service_module(
    override_tmp_dir: Path,
) -> None:
    """Verify expected behavior for read config rejects unresolvable service module."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bad_service_module.toml",
        """\
        [service.case]
        module = "gen_epix.nonexistent_module_path"
        class_name = "CaseService"
        """,
    )
    with pytest.raises(exc.InitializationServiceError):
        _read_config("CASEDB", extra_settings_files=[override_file])


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_read_config_rejects_unknown_repository_type(override_tmp_dir: Path) -> None:
    """Verify expected behavior for read config rejects unknown repository type."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bad_repository_type.toml",
        """\
        [repository.defaults]
        type = "NOT_A_TYPE"
        """,
    )
    with pytest.raises(ValidationError):
        _read_config("CASEDB", extra_settings_files=[override_file])


def test_sa_sql_without_credentials_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for sa sql without credentials fails closed."""
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__UID", raising=False)
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__PWD", raising=False)
    set_env_variables(AppType.COMMONDB, DevIdpConfig.NONE, DevRepositoryConfig.SA_SQL)
    with pytest.raises(ValidationError):
        AppCfg("COMMONDB", ServiceType, RepositoryType, log_any=False)


def test_sa_sql_with_credential_env_vars_constructs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for sa sql with credential env vars constructs."""
    monkeypatch.setenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__UID", "sa")
    monkeypatch.setenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__PWD", "Your_password123")
    set_env_variables(AppType.COMMONDB, DevIdpConfig.NONE, DevRepositoryConfig.SA_SQL)
    app_cfg = AppCfg("COMMONDB", ServiceType, RepositoryType, log_any=False)
    assert app_cfg.cfg["repository"]["defaults"]["props"]["uid"] == "sa"


def test_sa_sql_with_complete_connection_string_constructs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for sa sql with complete connection string
    constructs."""
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__UID", raising=False)
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__PWD", raising=False)
    set_env_variables(AppType.COMMONDB, DevIdpConfig.NONE, DevRepositoryConfig.SA_SQL)
    monkeypatch.setenv(
        "COMMONDB_REPOSITORY__DEFAULTS__PROPS__CONNECTION_STRING",
        "mssql+pyodbc:///?odbc_connect=DRIVER=X;SERVER=s;DATABASE=d;UID=u;PWD=from-key-vault",
    )
    app_cfg = AppCfg("COMMONDB", ServiceType, RepositoryType, log_any=False)
    assert app_cfg.cfg["repository"]["defaults"]["props"]["pwd"] == ""


def test_sa_sql_connection_string_with_blank_pwd_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for sa sql connection string with blank pwd fails
    closed."""
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__UID", raising=False)
    monkeypatch.delenv("COMMONDB_REPOSITORY__DEFAULTS__PROPS__PWD", raising=False)
    set_env_variables(AppType.COMMONDB, DevIdpConfig.NONE, DevRepositoryConfig.SA_SQL)
    monkeypatch.setenv(
        "COMMONDB_REPOSITORY__DEFAULTS__PROPS__CONNECTION_STRING",
        "mssql+pyodbc:///?odbc_connect=DRIVER=X;SERVER=s;DATABASE=d;UID=u;PWD=;",
    )
    with pytest.raises(ValidationError):
        AppCfg("COMMONDB", ServiceType, RepositoryType, log_any=False)


@pytest.mark.scenario_ids("TC-CFG-01-01")
def test_read_config_rejects_non_bool_feature_flag(override_tmp_dir: Path) -> None:
    """Verify expected behavior for read config rejects non bool feature flag."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bad_feature_flag.toml",
        """\
        [feature_flags]
        update_own_organization = "yes"
        """,
    )
    with pytest.raises(ValidationError):
        _read_config("CASEDB", extra_settings_files=[override_file])


@pytest.mark.scenario_ids("TC-CFG-01-01")
@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [("0", False), ("1", True), ("false", False), ("TRUE", True)],
)
def test_read_config_accepts_bool_like_string_feature_flag(
    override_tmp_dir: Path, raw_value: str, expected: bool
) -> None:
    """Verify expected behavior for read config accepts bool like string feature
    flag."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bool_like_feature_flag.toml",
        f"""\
        [feature_flags]
        update_own_organization = "{raw_value}"
        """,
    )
    payload = _read_config("CASEDB", extra_settings_files=[override_file])
    assert payload["feature_flag_update_own_organization"] is expected


def _capture_setup_warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []
    monkeypatch.setattr(
        BaseAppCfg._NULL_LOGGER,
        "warning",
        lambda msg, *args, **kwargs: (
            messages.append(str(msg)) if '"5be0d7a2"' in str(msg) else None
        ),
    )
    return messages


def test_unrecognised_settings_key_warns(
    override_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify expected behavior for unrecognised settings key warns."""
    messages = _capture_setup_warnings(monkeypatch)
    override_file = _write_override_file(
        override_tmp_dir,
        "typo.toml",
        """\
        [service.auth.props]
        root_token_time_to_liv = 5

        [app]
        prot = 1234
        """,
    )
    _read_config("CASEDB", extra_settings_files=[override_file])
    assert len(messages) == 1
    assert "service.auth.props.root_token_time_to_liv" in messages[0]
    assert "app.prot" in messages[0]


def test_valid_overlay_does_not_warn(
    override_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify expected behavior for valid overlay does not warn."""
    messages = _capture_setup_warnings(monkeypatch)
    override_file = _write_override_file(
        override_tmp_dir,
        "valid.toml",
        """\
        [app]
        port = 1234

        [feature_flags]
        update_own_organization = true

        [api]
        default_route = "/docs"
        """,
    )
    _read_config("CASEDB", extra_settings_files=[override_file])
    assert not messages


@pytest.mark.parametrize("app_name", ["CASEDB", "SEQDB", "OMOPDB", "COMMONDB"])
def test_default_configuration_does_not_warn(
    app_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify expected behavior for default configuration does not warn."""
    messages = _capture_setup_warnings(monkeypatch)
    _read_config(app_name)
    assert not messages


def _assert_standard_cache_control(http_header: dict[str, dict[str, str]]) -> None:
    """Assert every header block sets no-cache, no-store as Cache-Control.

    The block keys are sent as header names, so the key must be the standard
    name: "CacheControl" reached clients as an unknown "cachecontrol" header.
    """
    assert sorted(http_header) == ["auth", "general", "openapi"]
    for block, headers in http_header.items():
        assert headers.get("Cache-Control") == "no-cache, no-store", block
        assert "CacheControl" not in headers, block


@pytest.mark.parametrize("app_name", ["CASEDB", "SEQDB", "OMOPDB", "COMMONDB"])
def test_default_http_headers_use_standard_cache_control_name(app_name: str) -> None:
    """Verify expected behavior for default http headers use standard cache control
    name."""
    _assert_standard_cache_control(_read_config(app_name)["http_header"])


@pytest.mark.parametrize(
    "settings_file_key", ["EMPTY_DB_DICT", "EMPTY_DB_SQLITE_INMEM"]
)
def test_test_settings_files_use_standard_cache_control_name(
    settings_file_key: str,
) -> None:
    """Verify expected behavior for test settings files use standard cache control
    name."""
    payload = _read_config(
        "COMMONDB", settings_files=_TEST_CFG_FILES[settings_file_key]
    )
    _assert_standard_cache_control(payload["http_header"])


def test_legacy_cache_control_key_warns(
    override_tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Flag a deployment overlay that still uses the old "CacheControl" key."""
    messages = _capture_setup_warnings(monkeypatch)
    override_file = _write_override_file(
        override_tmp_dir,
        "legacy_cache_control.toml",
        """\
        [api.http_header.general]
        CacheControl = "no-cache, no-store"
        """,
    )
    payload = _read_config("CASEDB", extra_settings_files=[override_file])
    assert len(messages) == 1
    assert "api.http_header.general.cachecontrol" in messages[0]
    assert payload["http_header"]["general"]["Cache-Control"] == "no-cache, no-store"


def test_find_unrecognised_keys_helper() -> None:
    """Verify expected behavior for find unrecognised keys helper."""
    defaults = {"app": {"port": 1}, "service": {"auth": {"props": {"a": 1}}}}
    loaded = {
        "APP": {"port": 2, "prot": 3},
        "SERVICE": {
            "auth": {"props": {"a": 1, "idps_cfg": [{"name": "x"}], "b": {"c": 1}}}
        },
        "POST_HOOKS": [],
        "sevice": {"x": 1},
    }
    assert sorted(AppCfg._find_unrecognised_keys(loaded, defaults)) == [
        "app.prot",
        "service.auth.props.b",
        "sevice",
    ]


def test_base_app_cfg_properties_and_abstract_copy_contract() -> None:
    """Verify expected behavior for base app cfg properties and abstract copy
    contract."""

    class ConcreteBaseAppCfg(BaseAppCfg):
        """Support tests involving concrete base app cfg."""

        def copy_repository_files(
            self,
            tgt_dir: Path | str,
            service_type: Enum | None = None,
            on_exist: str = "skip",
        ) -> None:
            return None

    app_cfg = ConcreteBaseAppCfg()
    logger = logging.getLogger("test.base-app-cfg")
    app_cfg._name = None
    app_cfg._app_name = "sample"
    app_cfg._service_type_enum = ServiceType
    app_cfg._repository_type_enum = RepositoryType
    app_cfg._log_setup = False
    app_cfg._cfg = {}
    app_cfg._setup_logger = logger
    app_cfg._api_logger = logger
    app_cfg._app_logger = logger
    app_cfg._service_logger = logger
    app_cfg._repository_logger = logger

    with pytest.raises(ValueError, match="name is not set"):
        _ = app_cfg.name
    app_cfg._name = "sample-config"
    assert app_cfg.name == "sample-config"
    assert app_cfg.app_name == "sample"
    assert app_cfg.service_type_enum is ServiceType
    assert app_cfg.repository_type_enum is RepositoryType
    assert app_cfg.log_setup is False
    assert app_cfg.cfg == {}
    assert app_cfg.setup_logger is logger
    assert app_cfg.api_logger is logger
    assert app_cfg.app_logger is logger
    assert app_cfg.service_logger is logger
    assert app_cfg.repository_logger is logger
    with pytest.raises(NotImplementedError):
        BaseAppCfg.copy_repository_files(app_cfg, Path("."))


@pytest.mark.parametrize(
    ("logger_name", "parent_logger_name", "expected"),
    [
        ("sqlalchemy.engine.Engine", "sqlalchemy.engine", True),
        ("sqlalchemy.engine.pool.QueuePool", "sqlalchemy.engine", True),
        ("sqlalchemy.engine", "sqlalchemy.engine", False),
        ("sqlalchemy.engineer", "sqlalchemy.engine", False),
    ],
    ids=["direct-child", "nested-child", "same-name", "similar-prefix"],
)
def test_base_app_cfg_is_descendant_logger(
    logger_name: str, parent_logger_name: str, expected: bool
) -> None:
    assert BaseAppCfg._is_descendant_logger(logger_name, parent_logger_name) is expected


def test_prefix_helpers_support_prefixed_and_unprefixed_names() -> None:
    """Verify expected behavior for prefix helpers support prefixed and unprefixed
    names."""
    assert AppCfg._prefix_envvar("APP", "PORT") == "APP_PORT"
    assert AppCfg._prefix_envvar(None, "PORT") == "PORT"
    assert AppCfg._prefix_envvar("APP", "PORT", delimiter="__") == "APP__PORT"
    assert AppCfg._prefix_logger("app", "setup") == "app.setup"
    assert AppCfg._prefix_logger(None, "setup") == "setup"
    assert AppCfg._prefix_logger("app", "setup", delimiter="/") == "app/setup"


def test_constructor_applies_explicit_setup_logger_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for constructor applies explicit setup logger level."""
    applied_levels: list[str | int] = []
    monkeypatch.setattr(BaseAppCfg._NULL_LOGGER, "setLevel", applied_levels.append)

    _build_app_cfg(setup_logger_level=logging.ERROR)

    assert applied_levels == [logging.ERROR]


def test_repository_resolution_failure_raises_repository_initialization_error(
    override_tmp_dir: Path,
) -> None:
    """Verify expected behavior for repository resolution failure raises repository
    initialization error."""
    override_file = _write_override_file(
        override_tmp_dir,
        "bad_repository_module.toml",
        """\
        [repository.organization]
        module = "gen_epix.nonexistent_repository_module"
        class_name = "OrganizationRepository"
        """,
    )

    with pytest.raises(exc.RepositoryInitializationServiceError):
        _read_config("COMMONDB", extra_settings_files=[override_file])


def test_copy_repository_files_applies_destination_policies(tmp_path: Path) -> None:
    """Verify expected behavior for copy repository files applies destination
    policies."""
    service_type = next(iter(ServiceType))
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    source_file = source_dir / "repository.pkl"
    source_file.write_bytes(b"repository contents")
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    target_file = target_dir / source_file.name
    target_file.write_bytes(b"existing contents")

    skip_cfg = _build_repository_file_cfg(service_type, source_file)
    skip_cfg.copy_repository_files(str(target_dir))
    assert target_file.read_bytes() == b"existing contents"
    assert skip_cfg._cfg["repository"][service_type.value.lower()]["props"][
        "file"
    ] == str(target_file)

    overwrite_cfg = _build_repository_file_cfg(service_type, source_file)
    overwrite_cfg.copy_repository_files(target_dir, service_type, on_exist="overwrite")
    assert target_file.read_bytes() == b"repository contents"

    raise_cfg = _build_repository_file_cfg(service_type, source_file)
    with pytest.raises(FileExistsError, match="Destination file already exists"):
        raise_cfg.copy_repository_files(target_dir, service_type, on_exist="raise")


def test_copy_repository_files_validates_paths_and_handles_missing_files(
    tmp_path: Path,
) -> None:
    """Verify expected behavior for copy repository files validates paths and handles
    missing files."""
    service_type = next(iter(ServiceType))
    app_cfg = _build_repository_file_cfg(service_type, tmp_path / "missing.pkl")

    with pytest.raises(ValueError, match="is not a directory"):
        app_cfg.copy_repository_files(tmp_path / "missing-directory")
    with pytest.raises(ValueError, match="on_exist must be"):
        app_cfg.copy_repository_files(tmp_path, on_exist="invalid")

    with pytest.raises(FileNotFoundError, match="Source file not found"):
        app_cfg._copy_single_repository_file(service_type, tmp_path, "skip")
    no_file_cfg = _build_repository_file_cfg(service_type, None)
    no_file_cfg._copy_single_repository_file(service_type, tmp_path, "skip")
    no_file_cfg._cfg = {"repository": {}}
    no_file_cfg.copy_repository_files(tmp_path, service_type)

    source_file = tmp_path / "source.pkl"
    source_file.write_bytes(b"source")
    destination_file = tmp_path / "destination.pkl"
    destination_file.write_bytes(b"destination")
    with pytest.raises(NotImplementedError, match="not implemented"):
        app_cfg._handle_file_copy(source_file, destination_file, "copy")


@pytest.mark.parametrize(
    "unavailable_cfg", [{}, None], ids=["missing-log", "invalid-cfg"]
)
def test_resolve_log_level_tolerates_unavailable_settings(
    monkeypatch: pytest.MonkeyPatch, unavailable_cfg: Any
) -> None:
    """Verify expected behavior for resolve log level tolerates unavailable settings."""
    app_cfg, _, _ = _build_test_fixture(shared_handler=False, log_setup=False)
    app_cfg._cfg = unavailable_cfg
    monkeypatch.delenv("CASEDB_LOG_LEVEL", raising=False)

    assert app_cfg._resolve_log_level(None) == (
        None,
        "none",
        "CASEDB_LOG_LEVEL",
        None,
        None,
    )


def test_set_log_level_without_any_available_level_emits_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level without any available level emits
    diagnostic."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=True)
    app_cfg._cfg = {}
    monkeypatch.delenv("CASEDB_LOG_LEVEL", raising=False)
    _patch_logging_get_logger(monkeypatch, logger_map)

    app_cfg.set_log_level()

    diagnostic = _extract_diagnostic_payload(logger_map["casedb.setup"])
    assert diagnostic["resolved_level"] is None
    assert diagnostic["source"] == "none"


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_set_log_level_env_override_updates_uvicorn_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify expected behavior for set log level env override updates uvicorn error."""
    app_cfg, logger_map, _ = _build_test_fixture(shared_handler=False, log_setup=True)
    _patch_logging_get_logger(monkeypatch, logger_map)
    _patch_runtime_logger_dict(monkeypatch)
    monkeypatch.setenv("CASEDB_LOG_LEVEL", "WARNING")

    app_cfg.set_log_level()

    assert logger_map["uvicorn.error"].level == "WARNING"
    assert logger_map["casedb.setup"].level == "INFO"

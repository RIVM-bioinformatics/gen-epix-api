# pylint: disable=duplicate-code
# Pylint reports cross-module test duplicates against this module's line one.
# Keep the independent FastApp expectations in their owning tests.
"""Unit tests for the omopdb application composers."""

from gen_epix.omopdb import env

from ...util.mock_compat import Mock, patch


def _assert_composer_forwards_configuration(
    composer_class: type, base_class: type
) -> None:
    app_cfg = Mock()

    with patch.object(base_class, "__init__", return_value=None) as init:
        composer_class(app_cfg, log_setup=False, custom_option="value")

    init.assert_called_once_with(
        app_cfg,
        log_setup=False,
        domain=env.DOMAIN,
        sorted_service_types=env.model.SORTED_SERVICE_TYPES,
        model_class_map=env.model.COMMON_MODEL_MAP,
        command_class_map=env.command.COMMON_COMMAND_MAP,
        policy_class_map=env.COMMON_POLICY_MAP,
        permission_manager_class=env.PermissionManager,
        rbac_service_class=env.RbacService,
        feature_flag_enum_classes=(env.CommonFeatureFlag, env.enum.FeatureFlag),
        custom_option="value",
    )


def test_app_composer_forwards_configuration() -> None:
    """Forward omopdb registrations to the shared application composer."""
    _assert_composer_forwards_configuration(env.AppComposer, env.CommonAppComposer)


def test_no_app_composer_forwards_configuration() -> None:
    """Forward omopdb registrations to the shared no-app composer."""
    _assert_composer_forwards_configuration(env.NoAppComposer, env.CommonNoAppComposer)

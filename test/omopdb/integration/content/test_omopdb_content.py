"""Integration tests for OMOPDB operational content."""

import logging

import pytest

from gen_epix.commondb.domain import command as common_command
from gen_epix.commondb.domain.enum import AppType, DevRepositoryConfig
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.fastapp import CrudOperation
from gen_epix.omopdb.domain import command, enum
from test.omopdb.omopdb_test_client import OmopdbTestClient as Env
from test.test_client.enum import EnumTestType

TEST_TYPE = EnumTestType.OMOPDB_INTEGRATION_CONTENT
APP_CFGS = get_app_cfgs(
    AppType.OMOPDB,
    enum.ServiceType,
    enum.RepositoryType,
    TEST_TYPE,
    log_any=False,
)


@pytest.fixture(scope="module", name="env")
def get_test_client() -> Env:
    """Create an OMOPDB client backed by the demo dictionary repository."""
    return Env.get_test_client(  # type: ignore[return-value]
        test_type=TEST_TYPE.value,
        app_cfg=APP_CFGS[f"{TEST_TYPE.value}__{DevRepositoryConfig.DICT_DEMO.value}"],
        log_level=logging.ERROR,
        use_endpoints=False,
    )


class TestContent:
    """Exercise and clean up OMOPDB operational content."""

    def test_content(self, env: Env) -> None:
        """Reset demo operational data and then reference data."""
        root_user = env.get_root_user()
        assert env.handle(
            command.PersonCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )

        result = env.handle(command.DeleteAllOperationalDataCommand(user=root_user))

        assert result.success, {
            key: value[:300]
            for key, value in result.details.items()
            if isinstance(value, str)
        }
        assert set(result.details) == {
            model_class.ENTITY.name
            for model_class in command.DeleteAllOperationalDataCommand.SORTED_OPERATIONAL_DATA_MODEL_CLASSES
        }
        assert (
            env.handle(
                command.PersonCrudCommand(
                    user=root_user,
                    operation=CrudOperation.READ_ALL,
                )
            )
            == []
        )

        issuer_reads = [
            common_command.OrganizationIdentifierIssuerLinkCrudCommand(
                user=root_user, operation=CrudOperation.READ_ALL
            ),
            common_command.IdentifierIssuerCrudCommand(
                user=root_user, operation=CrudOperation.READ_ALL
            ),
        ]
        for issuer_read in issuer_reads:
            assert env.handle(issuer_read)

        ref_result = env.handle(command.DeleteAllRefDataCommand(user=root_user))
        assert ref_result.success, {
            key: value[:300]
            for key, value in ref_result.details.items()
            if isinstance(value, str)
        }
        assert set(ref_result.details) == {
            model_class.ENTITY.name
            for model_class in command.DeleteAllRefDataCommand.SORTED_REF_DATA_MODEL_CLASSES
        }
        for issuer_read in issuer_reads:
            assert env.handle(issuer_read) == []
        assert (
            env.handle(
                command.VocabularyCrudCommand(
                    user=root_user,
                    operation=CrudOperation.READ_ALL,
                )
            )
            == []
        )

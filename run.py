import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import fire

from gen_epix.commondb.domain.enum import (
    AppType,
    AppTypeSet,
    DevIdpConfig,
    DevRepositoryConfig,
)
from gen_epix.commondb.domain.util import set_env_variables


class Run:
    APP_URI: ClassVar[dict[AppType, dict[str, str | int]]] = {
        AppType.CASEDB: {
            "app": "gen_epix.casedb.app:FAST_API",
            "host": "0.0.0.0",
            "port": 8000,
        },
        AppType.SEQDB: {
            "app": "gen_epix.seqdb.app:FAST_API",
            "host": "0.0.0.0",
            "port": 8001,
        },
        AppType.OMOPDB: {
            "app": "gen_epix.omopdb.app:FAST_API",
            "host": "0.0.0.0",
            "port": 8002,
        },
        AppType.COMMONDB: {
            "app": "gen_epix.commondb.app:FAST_API",
            "host": "0.0.0.0",
            "port": 8010,
        },
    }

    APP_SSL_KEYFILE = "./cert/key.pem"
    APP_SSL_CERTFILE = "./cert/cert.pem"

    ETL_ENV: ClassVar[dict[AppType, dict[str, str | list[str]]]] = {
        AppType.CASEDB: {
            "module_root": "gen_epix.casedb",
            "targets": [
                "geo",
                "ontology",
                "organization",
                "case",
                "abac",
                "system",
            ],
            "other_targets": ["seqdb"],
        },
        AppType.SEQDB: {
            "module_root": "gen_epix.seqdb",
            "targets": ["organization", "system", "abac", "file", "seq"],
        },
        AppType.OMOPDB: {
            "module_root": "gen_epix.omopdb",
            "targets": ["organization", "system", "abac", "omop"],
        },
        AppType.COMMONDB: {
            "module_root": "gen_epix.commondb",
            "targets": ["organization", "system", "abac"],
        },
    }
    DEFAULT_PYTEST_ARGS = [
        "-s",
        "-v",
        "-W",
        "ignore::DeprecationWarning",
        "-W",
        "ignore::pytest.PytestAssertRewriteWarning",
        "-W",
        "ignore::sqlalchemy.exc.SAWarning",
    ]

    ## api
    def api(
        self,
        app_type: str,
        idp_config: str,
        dev_repository_config: str,
        reload: bool = True,
    ) -> None:
        import uvicorn

        app_type_enum = AppType[app_type.upper()]
        idp_config_enum = DevIdpConfig[idp_config.upper()]
        dev_repository_config_enum = DevRepositoryConfig[dev_repository_config.upper()]
        # Set environment variables
        set_env_variables(app_type_enum, idp_config_enum, dev_repository_config_enum)
        logging_file: str = os.environ[f"{app_type_enum.value.upper()}_LOG_CONFIG_FILE"]
        # Run app
        uri_cfg = Run.APP_URI[app_type_enum]
        ssl_keyfile = (
            Run.APP_SSL_KEYFILE if Path(Run.APP_SSL_KEYFILE).exists() else None
        )
        ssl_certfile = (
            Run.APP_SSL_CERTFILE if Path(Run.APP_SSL_CERTFILE).exists() else None
        )
        # profiler = pyinstrument.Profiler(async_mode="enabled")
        # profiler.start()
        uvicorn.run(
            uri_cfg["app"],
            host=uri_cfg["host"],
            port=uri_cfg["port"],
            reload=reload,
            ssl_keyfile=ssl_keyfile,
            ssl_certfile=ssl_certfile,
            log_config=logging_file,
        )

    def api_platform_local_mock_dict_demo(self) -> None:
        from test.end_to_end.casedb_seqdb_connection.envvar import set_envvar
        from test.test_client.start_all_services import run_platform

        set_envvar(use_dict_repository=True)
        run_platform(start_omopdb=True)

    def api_platform_local_mock_sa_sql_demo(self) -> None:
        from test.end_to_end.casedb_seqdb_connection.envvar import set_envvar
        from test.test_client.start_all_services import run_platform

        set_envvar(use_dict_repository=False)
        run_platform(start_omopdb=True)

    ## env

    def env_casedb(self) -> None:
        pass

    def env_seqdb(self) -> None:
        pass

    def env_omopdb(self) -> None:
        pass

    def env_commondb(self) -> None:
        pass

    ## etl
    def etl_load_demo_data(
        self,
        app_type: AppType | str,
        connect_timeout: float = 1,
        verbose: bool = True,
        load_sa_sql: bool = False,
    ) -> None:
        from gen_epix.commondb.domain.util import load_demo_data

        # Set all environment variables
        set_env_variables(
            AppType.ALL, DevIdpConfig.IDPS, DevRepositoryConfig.DICT_EMPTY
        )
        if isinstance(app_type, str):
            app_type = AppType[app_type.upper()]
        assert isinstance(app_type, AppType)
        # Special case: apply to all apps
        if app_type == AppType.ALL:
            for app_type2 in AppTypeSet.ALL.value:
                module_root: str = Run.ETL_ENV[app_type2]["module_root"]
                load_demo_data(
                    app_type2,
                    module_root,
                    connect_timeout=connect_timeout,
                    verbose=verbose,
                    load_sa_sql=load_sa_sql,
                )
            return
        module_root: str = Run.ETL_ENV[app_type]["module_root"]
        load_demo_data(
            app_type,
            module_root,
            connect_timeout=connect_timeout,
            verbose=verbose,
            load_sa_sql=load_sa_sql,
        )

    ## test
    def test_all(self, include_e2e: bool = True) -> None:
        pytest_args = (
            Run.DEFAULT_PYTEST_ARGS
            + [
                "test/biocodec/unit",
                "test/biocodec/integration",
                "test/filter/unit",
                "test/transform/unit",
                "test/etl/unit",
                "test/fastapp/unit",
                "test/fastapp/integration",
                "test/commondb/unit",
                "test/commondb/integration",
                "test/casedb/unit",
                "test/casedb/integration",
                "test/seqdb/unit",
                "test/seqdb/integration",
                "test/omopdb/unit",
                "test/omopdb/integration",
                "test/general/unit/startup_benchmark",
                "test/general/integration/startup_benchmark",
                "test/general/docs",
                "test/general/migrations",
                # The other tests in test/general/code are not normally included
                "test/general/code/test_general_client_import_isolation.py",
                "test/general/code/test_general_dependency_list.py",
                "test/general/code/test_general_lazy_exports.py",
            ]
            + (["test/end_to_end"] if include_e2e else [])
            + [
                "test/util",
                "test/test_client/oauth",
                # Not normally included, uncomment if needed
                # "test/casedb/performance",
                # "test/seqdb/performance",
                # "test/omopdb/performance",
                # "test/commondb/performance",
                # "test/fastapp/performance",
                # "test/general/code",
            ]
        )

        self._test_with_coverage(pytest_args)

    def _test_with_coverage(self, pytest_args: list[str]) -> None:
        import subprocess

        test_run = subprocess.run(
            [
                sys.executable,
                "-m",
                "coverage",
                "run",
                "--source=gen_epix",
                "-m",
                "pytest",
            ]
            + pytest_args,
            check=False,
        )
        # Generate HTML report
        html_report = subprocess.run(
            [
                sys.executable,
                "-m",
                "coverage",
                "html",
                "-d",
                "test/output/coverage.html",
            ],
            check=False,
        )
        # Generate XML report
        xml_report = subprocess.run(
            [sys.executable, "-m", "coverage", "xml", "-o", "test/output/coverage.xml"],
            check=False,
        )

        failures: list[str] = []
        if test_run.returncode != 0:
            failures.append(
                "pytest test all failed likely due to test failures or errors"
            )
        if html_report.returncode != 0:
            failures.append(
                "coverage html report generation failed with exit status "
                f"{html_report.returncode}"
            )
        if xml_report.returncode != 0:
            failures.append(
                "coverage xml report generation failed with exit status "
                f"{xml_report.returncode}"
            )
        if failures:
            raise RuntimeError("; ".join(failures))

    def test_all_incl_performance(self) -> None:
        import pytest

        pytest.main(Run.DEFAULT_PYTEST_ARGS + ["."])

    def test_all_unit(self) -> None:
        self._test_with_coverage(
            Run.DEFAULT_PYTEST_ARGS
            + [
                "test/general/unit/startup_benchmark",
                "test/biocodec/unit",
                "test/filter/unit",
                "test/transform/unit",
                "test/etl/unit",
                "test/fastapp/unit",
                "test/seqdb/unit",
                "test/commondb/unit",
                "test/casedb/unit",
                "test/omopdb/unit",
                "test/test_client/oauth",
            ]
        )

    def test_all_integration(self) -> None:
        import pytest

        pytest.main(
            Run.DEFAULT_PYTEST_ARGS
            + [
                "test/general/integration/startup_benchmark",
                "test/biocodec/integration",
                "test/fastapp/integration",
                "test/commondb/integration",
                "test/casedb/integration",
                "test/seqdb/integration",
                "test/omopdb/integration",
            ]
        )

    def test_all_end_to_end(self) -> None:
        import pytest

        pytest.main(
            Run.DEFAULT_PYTEST_ARGS
            + [
                "test/general/integration/startup_benchmark",
                "test/biocodec/integration",
                "test/fastapp/integration",
                "test/commondb/integration",
                "test/casedb/integration",
                "test/seqdb/integration",
                "test/omopdb/integration",
            ]
        )

    def test_all_performance(self) -> None:
        import pytest

        pytest.main(
            Run.DEFAULT_PYTEST_ARGS
            + [
                "test/end_to_end",
            ]
        )

    def run_test(self, folders: str, *additional_paths: str) -> None:
        """Run tests in specified folders or test files.

        Args:
            folders: A folder path, test-file path, or JSON-encoded list of paths.
            *additional_paths: Additional folder or test-file paths.
        """
        import json

        import pytest

        # parse folders
        if isinstance(folders, list):
            folder_list = folders
        elif isinstance(folders, str):
            if Path(folders).is_dir() or Path(folders).is_file():
                folder_list = [folders]
            else:
                folder_list = json.loads(folders)
        else:
            raise ValueError("Invalid type for folders argument")

        folder_list.extend(additional_paths)
        pytest.main(Run.DEFAULT_PYTEST_ARGS + folder_list)

    ## Other

    def other_general_generate_uuids(
        self, n_rows: int = 1000, n_cols: int = 100
    ) -> None:
        from test.test_client.util import generate_uuids

        generate_uuids(n_rows=n_rows, n_cols=n_cols)

    def other_general_generate_hex_strings(
        self, n_rows: int = 1000, length: int = 8
    ) -> None:
        from test.test_client.util import generate_hex_strings

        generate_hex_strings(n_rows=n_rows, length=length)

    def other_general_run_linters(self) -> None:
        from test.test_client.linter import Linter

        file_basename = Path(__file__).parent / "test" / "output" / "linter"

        linter = Linter()
        linter.run_all(file_basename=file_basename)

    def other_general_run_pylint(self) -> None:
        from test.test_client.linter import Linter

        filter_on_codes = {
            "W0102",
            "E1101",
            "R1728",
            "W0212",
        }
        filter_on_codes = None

        file = Path(__file__).parent / "test" / "output" / "linter.pylint.txt"
        now_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        file2 = (
            Path(__file__).parent / "test" / "output" / f"linter.{now_str}.pylint.txt"
        )
        linter = Linter()
        output = linter.run_pylint(file=file, filter_on_codes=filter_on_codes)
        file2.write_text(output, encoding="utf-8")
        for line in linter.parse_pylint_for_issue_lines(
            file, filter_on_codes=filter_on_codes
        ):
            print(line)

    def other_general_run_ruff(self) -> None:
        from test.test_client.linter import Linter

        file = Path(__file__).parent / "test" / "output" / "linter.ruff.txt"
        now_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        file2 = Path(__file__).parent / "test" / "output" / f"linter.{now_str}.ruff.txt"
        linter = Linter()
        output = linter.run_ruff(file=file)
        file2.write_text(output, encoding="utf-8")
        print(output, end="")

    def other_general_analyse_pylint_code_impact(self) -> None:

        from test.test_client.linter import Linter

        linter = Linter()
        linter.analyse_pylint_code_impact()

    def other_general_run_mypy(self) -> None:
        from test.test_client.linter import Linter

        filter_on_codes = {
            "no-untyped-def",
            "unreachable",
        }
        # filter_on_codes = None

        file = Path(__file__).parent / "test" / "output" / "linter.mypy.txt"
        now_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        file2 = Path(__file__).parent / "test" / "output" / f"linter.{now_str}.mypy.txt"
        linter = Linter()
        linter.run_mypy(file=file, filter_on_codes=filter_on_codes)
        file2.write_text(file.read_text(encoding="utf-8"), encoding="utf-8")
        for line in linter.parse_mypy_for_issue_lines(
            file, filter_on_codes=filter_on_codes
        ):
            print(line)

    def other_casedb_parse_user_journey_from_debug_log(
        self, path: str | None = None, version: int | None = None
    ) -> None:
        from test.test_client.log_parser import LogParser, LogType
        from test.test_client.log_parser_v1 import V1LogParser
        from test.test_client.log_parser_v2 import V2LogParser

        if path:
            path_obj = Path(path)
        else:
            path_obj = Path("test") / "output" / "log.debug.txt"
        out_log_excel_file = str(path_obj.parent / "log.debug.xlsx")
        out_user_journey_file = str(path_obj.parent / "log.user_journey.pkl.gz")
        path = str(path_obj)

        log_parser: LogParser
        if not version or version == 2:
            log_parser = V2LogParser(path)
        elif version == 1:
            log_parser = V1LogParser(path, log_type=LogType.AZURE)
        else:
            raise ValueError(f"Invalid version: {version}")
        log_parser.parse()
        log_parser.to_excel(out_log_excel_file)
        user_journey = log_parser.create_user_journey()
        user_journey.to_pickle(out_user_journey_file)

    def other_general_generate_erm_diagrams(self) -> None:
        from docs.erm.erm_graphviz import GraphvizErmGenerator
        from docs.erm.erm_mermaid import MermaidErmGenerator

        out_dir = Path(__file__).parent / "docs" / "erm"
        GraphvizErmGenerator().generate_erm_diagrams(out_dir)
        MermaidErmGenerator().generate_erm_diagrams(out_dir)

    def other_oauth_server_start(self) -> None:

        from test.test_client.oauth.start_server import start_server

        start_server()

    def other_graphify_update(self) -> None:
        """Update the knowledge graph by running the graphify pipeline.

        Runs graphify-out/graphify_update.py to regenerate the graph.json,
        GRAPH_REPORT.md, and related artifacts in graphify-out/.

        The script is idempotent and uses caching for performance.
        """
        import subprocess

        script_path = Path(__file__).parent / "graphify-out" / "graphify_update.py"
        result = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=Path(__file__).parent,
            capture_output=False,
        )
        sys.exit(result.returncode)


if __name__ == "__main__":
    fire.Fire(Run)

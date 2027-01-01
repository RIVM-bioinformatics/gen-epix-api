"""Test connection between casedb, seqdb and/or omopdb"""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

import logging
from collections.abc import Generator
from pathlib import Path
from uuid import UUID

import pytest
import yaml

import gen_epix.commondb.test.util as test_util
from gen_epix.casedb.config import CasedbAppCfg
from gen_epix.casedb.domain import command, model
from gen_epix.casedb.domain import enum as enum
from gen_epix.casedb.env import AppComposer as CasedbAppComposer
from gen_epix.commondb.app_setup import create_fast_api
from gen_epix.fastapp import CrudOperation, exc
from gen_epix.seqdb.api.router import create_routers as seqdb_create_routers
from gen_epix.seqdb.config import SeqdbAppCfg
from gen_epix.seqdb.domain.enum import QualityControlResult
from gen_epix.seqdb.env import AppComposer as SeqdbAppComposer
from test.end_to_end.casedb_seqdb_connection.envvar import set_envvar
from test.test_client.enum import ServerType
from test.test_client.oauth.server import LOGGER as OAUTH_LOGGER
from test.test_client.server_manager import ServerManager

pytestmark = pytest.mark.e2e

VERBOSE = False  # Use for debugging

SSL_CERTFILE = Path("cert/cert.pem").absolute().as_posix()
SSL_KEYFILE = Path("cert/key.pem").absolute().as_posix()


@pytest.mark.scenario_ids("TC-LOG-01-01")
def test_logging_config_contract_includes_uvicorn_json_loggers() -> None:
    # Config-contract test: validating the E2E logging.yaml shape directly instead of booting servers
    config_path = Path(__file__).with_name("logging.yaml")
    with config_path.open("rt", encoding="utf-8") as handle:
        config = yaml.safe_load(handle)

    # Uvicorn logger names must be present so server logs use the same
    # handler/formatter strategy as app logs in end-to-end runs.
    loggers = config["loggers"]
    assert "uvicorn.error" in loggers
    assert "uvicorn.access" in loggers
    assert loggers["uvicorn.error"]["handlers"] == ["console"]
    assert loggers["uvicorn.access"]["handlers"] == ["console"]

    # Console handler must route through the JSON formatter contract that emits
    # the structured fields used downstream (ts/level/logger/etc.).
    handlers = config["handlers"]
    formatters = config["formatters"]
    assert handlers["console"]["formatter"] == "json"
    assert (
        formatters["json"]["()"]
        == "gen_epix.commondb.config.json_logging.JsonFormatter"
    )
    assert formatters["json"]["redacted_value"] == "[REDACTED]"
    assert "client_secret" in formatters["json"]["sensitive_keys"]

    # The uvicorn.access logger must declare the structured access-log filter
    # so HTTP fields (method/path/status) land as proper JSON keys in Monitoring Platform.
    filters = config.get("filters", {})
    assert "uvicorn_access_structured" in filters
    assert (
        filters["uvicorn_access_structured"]["()"]
        == "gen_epix.commondb.config.json_logging.UvicornAccessLogFilter"
    )
    assert loggers["uvicorn.access"].get("filters") == ["uvicorn_access_structured"]


@pytest.fixture(scope="function")
def oauth_server(free_tcp_port: int) -> Generator[ServerManager]:
    """Start OAuth server and create CASEDB_FOR_SEQDB client."""

    orig_level = OAUTH_LOGGER.level
    OAUTH_LOGGER.setLevel(logging.DEBUG if VERBOSE else logging.FATAL)
    with ServerManager(
        service=ServerType.OAUTH,
        port=free_tcp_port,
        ssl_keyfile=SSL_KEYFILE,
        ssl_certfile=SSL_CERTFILE,
    ) as server:
        if not server.start():
            pytest.fail("Failed to start OAuth server")

        # Add the CASEDB_FOR_SEQDB client
        success = server.add_client(
            client_id="CASEDB_FOR_SEQDB",
            client_secret="CASEDB_FOR_SEQDB_CLIENT_SECRET",
            audience="SEQDB",
            scopes=["openid", "profile", "aud"],
        )
        if not success:
            OAUTH_LOGGER.setLevel(orig_level)
            pytest.fail("Failed to add CASEDB_FOR_SEQDB client")

        yield server
    OAUTH_LOGGER.setLevel(orig_level)


@pytest.fixture(scope="function")
def oauth_discovery_settings_file(oauth_server: ServerManager, tmp_path: Path) -> Path:
    """Create identity-provider settings for the isolated OAuth server port."""
    settings_file = tmp_path / "oauth-discovery.toml"
    identity_provider_file = Path(__file__).with_name("identity_provider.toml")
    settings_file.write_text(
        identity_provider_file.read_text(encoding="utf-8").replace(
            "https://127.0.0.1:5443", f"https://127.0.0.1:{oauth_server.port}"
        ),
        encoding="utf-8",
    )
    return settings_file


@pytest.fixture(scope="function", autouse=True)
def suppress_logs_when_not_verbose() -> Generator[None]:
    """Suppress log output for this module unless VERBOSE is explicitly enabled."""
    if VERBOSE:
        yield
        return
    previous_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous_disable)


@pytest.fixture(scope="function")
def seqdb_server(
    oauth_discovery_settings_file: Path,
) -> Generator[ServerManager]:
    """Start seqdb server on port 8001."""
    # Set environment variables for both casedb and seqdb
    set_envvar(oauth_discovery_settings_file)

    # Create seqdb app and fastapi instance
    seqdb_app_cfg = SeqdbAppCfg(log_any=VERBOSE)
    seqdb_app_composer = SeqdbAppComposer(seqdb_app_cfg, log_setup=VERBOSE)
    seqdb_app = seqdb_app_composer.app
    seqdb_fastapi_app = create_fast_api(
        app=seqdb_app,
        create_routers_fn=seqdb_create_routers,
        app_id=seqdb_app_composer.app.generate_id(),
        setup_logger=seqdb_app_cfg.setup_logger if VERBOSE else None,
        api_logger=seqdb_app_cfg.api_logger if VERBOSE else None,
        debug=VERBOSE,
    )

    openapi = seqdb_fastapi_app.openapi()
    schemas = openapi["components"]["schemas"]
    response = openapi["paths"]["/v1/retrieve/seq_distances_by_seq_profiles"]["post"][
        "responses"
    ]["200"]
    items = response["content"]["application/json"]["schema"]["items"]
    assert items["$ref"] == "#/components/schemas/FilteredSeqDistance"
    assert "is_qc_excluded" in schemas["FilteredSeqDistance"]["required"]
    assert (
        "allowed_qc_results"
        in schemas["CalculatePhylogeneticTreeRequestBody"]["properties"]
    )

    with ServerManager(
        service=ServerType.SEQDB,
        app=seqdb_fastapi_app,
        host="127.0.0.1",
        port=8003,
        ssl_certfile=SSL_CERTFILE,
        ssl_keyfile=SSL_KEYFILE,
    ) as server:
        if not server.start():
            pytest.fail("Failed to start seqdb server")
        yield server


@pytest.mark.scenario_ids("TC-SEC-28-06", "TC-SEC-31-01", "TC-SEC-07-01")
def test_casedb_seqdb_connection(
    oauth_server: ServerManager,
    oauth_discovery_settings_file: Path,
    seqdb_server: ServerManager,
) -> None:
    """Test casedb to seqdb connection with OAuth authentication."""
    # Set environment variables for both casedb and seqdb
    set_envvar(oauth_discovery_settings_file)
    protocol = "https" if SSL_CERTFILE and SSL_KEYFILE else "http"

    # Create casedb app instance
    casedb_app_cfg = CasedbAppCfg(log_any=VERBOSE)
    casedb_app_composer = CasedbAppComposer(
        casedb_app_cfg, log_any=VERBOSE, log_setup=VERBOSE
    )
    casedb_app = casedb_app_composer.app

    # Test that the OAuth server is accessible
    import httpx

    with httpx.Client(timeout=5.0, verify=SSL_CERTFILE) as client:
        response = client.get(f"{protocol}://localhost:{oauth_server.port}/health")
        assert response.status_code == 200
        if VERBOSE:
            logging.info("OAuth server is accessible")

    # Test that the seqdb server is accessible
    with httpx.Client(timeout=5.0, verify=SSL_CERTFILE) as client:
        response = client.get(f"{protocol}://127.0.0.1:8003/v1/health")
        assert response.status_code == 200
        if VERBOSE:
            logging.info("seqdb server is accessible")

    # Verify OAuth discovery endpoint
    with httpx.Client(timeout=5.0, verify=SSL_CERTFILE) as client:
        response = client.get(
            f"{protocol}://localhost:{oauth_server.port}/.well-known/openid-configuration"
        )
        assert response.status_code == 200
        discovery_data = response.json()
        assert "token_endpoint" in discovery_data
        if VERBOSE:
            logging.info("OAuth discovery endpoint is accessible")

    # Create root user
    root_user = test_util.create_root_user_from_claims(
        casedb_app_composer.cfg, casedb_app
    )

    # Get all RefCols, Cols and Cases
    ref_cols: dict[UUID, model.RefCol] = {
        x.id: x
        for x in casedb_app.handle(
            command.RefColCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
    }
    cols: dict[UUID, model.Col] = {
        x.id: x
        for x in casedb_app.handle(
            command.ColCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
    }
    cases: list[model.Case] = casedb_app.handle(
        command.CaseCrudCommand(
            user=root_user,
            operation=CrudOperation.READ_ALL,
        )
    )

    # Test phylogenetic tree retrieval (which calls seqdb)
    is_phylogenetic_tree_retrieved = False
    is_similar_cases_retrieved = False
    genetic_distance_col_ids: list[UUID] = [
        x.id  # type: ignore[misc]
        for x in cols.values()
        if ref_cols[x.ref_col_id].col_type == enum.ColType.GENETIC_DISTANCE
    ]
    phylogenetic_tree: model.PhylogeneticTree | None = None
    similar_case_ids: list[UUID] = []
    selected_distance_col: model.Col | None = None
    selected_case_ids: list[UUID] = []
    for col_id in genetic_distance_col_ids:
        col = cols[col_id]
        assert col.genetic_sequence_col_id is not None
        col = cols[col_id]
        case_ids = [
            case.id
            for case in cases
            if col.id is not None
            and case.case_type_id == col.case_type_id
            and case.id is not None
            and case.content.get(col.id)
        ][:10]
        if len(case_ids) < 2:
            continue
        if len(case_ids) > 5:
            case_ids = case_ids[0:5]
        if col.tree_algorithm_codes and col.id:
            for tree_algorithm_code in col.tree_algorithm_codes:
                selected_distance_col = col
                selected_case_ids = case_ids
                phylogenetic_tree = casedb_app.handle(
                    command.RetrievePhylogeneticTreeByCasesCommand(
                        user=root_user,
                        case_type_id=col.case_type_id,
                        genetic_distance_col_id=col.id,
                        tree_algorithm=tree_algorithm_code,
                        case_ids=case_ids,
                    )
                )
                is_phylogenetic_tree_retrieved = True
                for allowed in (set(), {QualityControlResult.FAIL}):
                    filtered_tree = casedb_app.handle(
                        command.RetrievePhylogeneticTreeByCasesCommand(
                            user=root_user,
                            case_type_id=col.case_type_id,
                            genetic_distance_col_id=col.id,
                            tree_algorithm=tree_algorithm_code,
                            case_ids=case_ids,
                            allowed_qc_results=allowed,
                        )
                    )
                    assert set(phylogenetic_tree.profile_ids) <= (
                        set(filtered_tree.qc_excluded_profile_ids)
                        | set(filtered_tree.profile_ids)
                    )
                    if not allowed:
                        assert filtered_tree.newick_repr == "();"
                similar_cases: command.RetrieveSimilarCasesReturnValue = (
                    casedb_app.handle(
                        command.RetrieveSimilarCasesCommand(
                            user=root_user,
                            case_type_id=col.case_type_id,
                            genetic_distance_col_id=col.id,
                            case_ids=case_ids[0:5],
                            max_distance=5,
                        )
                    )
                )
                similar_case_ids = [x.id for x in similar_cases.cases]
                if len(similar_case_ids) > 0:
                    is_similar_cases_retrieved = True
                break
        if is_phylogenetic_tree_retrieved and is_similar_cases_retrieved:
            break

    assert isinstance(phylogenetic_tree, model.PhylogeneticTree)
    assert isinstance(similar_case_ids, list)
    assert len(similar_case_ids) > 0
    assert any(isinstance(case_id, UUID) for case_id in similar_case_ids)

    assert selected_distance_col is not None
    assert selected_distance_col.id is not None
    filtered_distances: list[model.CaseSeqDistance] = casedb_app.handle(
        command.RetrieveSeqDistancesByCasesCommand(
            user=root_user,
            case_type_id=selected_distance_col.case_type_id,
            genetic_distance_col_id=selected_distance_col.id,
            case_ids=selected_case_ids,
            filter_other_cases=True,
        )
    )
    unfiltered_distances: list[model.CaseSeqDistance] = casedb_app.handle(
        command.RetrieveSeqDistancesByCasesCommand(
            user=root_user,
            case_type_id=selected_distance_col.case_type_id,
            genetic_distance_col_id=selected_distance_col.id,
            case_ids=selected_case_ids,
            filter_other_cases=False,
        )
    )
    assert (
        casedb_app.handle(
            command.RetrieveSeqDistancesByCasesCommand(
                user=root_user,
                case_type_id=selected_distance_col.case_type_id,
                genetic_distance_col_id=selected_distance_col.id,
                case_ids=[],
            )
        )
        == []
    )

    assert filtered_distances
    rejected_distances: list[model.CaseSeqDistance] = casedb_app.handle(
        command.RetrieveSeqDistancesByCasesCommand(
            user=root_user,
            case_type_id=selected_distance_col.case_type_id,
            genetic_distance_col_id=selected_distance_col.id,
            case_ids=selected_case_ids,
            allowed_qc_results=set(),
            filter_other_cases=False,
        )
    )
    assert [row.id for row in rejected_distances] == selected_case_ids
    assert all(row.is_qc_excluded and not row.distances for row in rejected_distances)
    assert [row.seq_profile_id for row in rejected_distances] == [
        row.seq_profile_id for row in filtered_distances
    ]
    filtered_case_ids = [distance.id for distance in filtered_distances]
    unfiltered_case_ids = [distance.id for distance in unfiltered_distances]
    assert len(filtered_case_ids) == len(set(filtered_case_ids))
    assert set(filtered_case_ids) == set(selected_case_ids)
    assert set(unfiltered_case_ids) == set(selected_case_ids)

    filtered_maps: dict[UUID, dict[UUID, float]] = {}
    unfiltered_maps: dict[UUID, dict[UUID, float]] = {}
    for filtered_distance in filtered_distances:
        filtered_map = filtered_distance.distances
        assert set(filtered_map) <= set(selected_case_ids)
        assert all(
            isinstance(distance, float) and distance >= 0
            for distance in filtered_map.values()
        )
        filtered_maps[filtered_distance.id] = filtered_map

    for unfiltered_distance in unfiltered_distances:
        unfiltered_map = unfiltered_distance.distances
        assert all(
            isinstance(distance, float) and distance >= 0
            for distance in unfiltered_map.values()
        )
        unfiltered_maps[unfiltered_distance.id] = unfiltered_map

    requested_case_id_set = set(selected_case_ids)
    for case_id, filtered_map in filtered_maps.items():
        restricted_unfiltered_map = {
            target_case_id: distance
            for target_case_id, distance in unfiltered_maps[case_id].items()
            if target_case_id in requested_case_id_set
        }
        assert restricted_unfiltered_map == filtered_map

    assert phylogenetic_tree.leaf_ids is not None
    assert phylogenetic_tree.profile_ids is not None
    assert len(phylogenetic_tree.leaf_ids) == len(phylogenetic_tree.profile_ids)
    assert phylogenetic_tree.newick_repr.rstrip().endswith(";")
    assert all(
        str(leaf_id) in phylogenetic_tree.newick_repr
        for leaf_id in phylogenetic_tree.leaf_ids
    )
    assert set(phylogenetic_tree.leaf_ids) <= set(filtered_case_ids)

    genetic_sequence_cols = [
        x
        for x in cols.values()
        if ref_cols[x.ref_col_id].col_type == enum.ColType.GENETIC_SEQUENCE
    ]
    fasta_retrieved = False
    for genetic_sequence_col in genetic_sequence_cols:
        assert genetic_sequence_col.id is not None
        candidate_case_ids = [
            case.id
            for case in cases
            if case.case_type_id == genetic_sequence_col.case_type_id
            and case.id is not None
        ][:10]
        if not candidate_case_ids:
            continue
        try:
            fasta_iter = casedb_app.handle(
                command.RetrieveGeneticSequenceFastaByCaseCommand(
                    user=root_user,
                    case_type_id=genetic_sequence_col.case_type_id,
                    genetic_sequence_col_id=genetic_sequence_col.id,
                    case_ids=candidate_case_ids,
                )
            )
            # Read a few chunks to validate FASTA-like content
            chunks_read = 0
            for chunk in fasta_iter:
                # Expect FASTA header or sequence lines
                if chunk.strip():
                    assert chunk.startswith(">") or chunk.strip().isalpha()
                    fasta_retrieved = True
                chunks_read += 1
                if chunks_read >= 10:
                    break
        except exc.InvalidIdsError:
            continue
        if fasta_retrieved:
            break

    assert fasta_retrieved

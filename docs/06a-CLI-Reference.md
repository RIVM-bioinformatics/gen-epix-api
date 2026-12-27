Creation Date: March 1, 2026

# CLI Reference

Use `biocodec` for biological data encoding and `run.py` for project operations.
`run.py` uses [Python Fire](https://github.com/google/python-fire) to expose every public method on the `Run` class as a subcommand (`uv run python run.py <method_name> [args]`).

For configuration context, see [05-Configuration-and-Runtime](./05-Configuration-and-Runtime.md). For development workflows, see [06-Development-Guide](./06-Development-Guide.md).

---

## biocodec

The [client installation](./06-Development-Guide.md) includes `biocodec`;
the server extra is not required. `python -m gen_epix.biocodec` accepts the
same arguments. From a development checkout, prefix commands with `uv run`.

```sh
biocodec types
biocodec seq codecs
biocodec seq encode --codec adaptive -o encoded.fa input.fa
biocodec seq inspect encoded.fa
biocodec seq decode -o decoded.fa encoded.fa
```

`seq` selects sequence data. `--codec` selects an encoder. `adaptive` chooses
a native codec for each contig; decoding and inspection identify the codec
from each frame. Use `biocodec seq encode --help` for all encoder options.

- Encoded files preserve FASTA headers and order, but the payload is a **text
  representation of a binary frame**, not sequence data. Base64 is the default.
  If you use `--payload-encoding hex`, pass it to inspection and decoding too.
  `--encoding` separately controls FASTA text (default ASCII).
- Input paths support plain and gzip FASTA. Use `-` for plain stdin. Encode
  and decode write plain FASTA to stdout unless `-o` specifies a file. Output
  contains canonical sequences on decode, not the original case or wrapping.
  `--filter-gaps` removes target gaps irreversibly during encoding.
- Supply `--reference ref.fa` for reference-dependent frames, including JDNA.
  Use the same single-contig reference for encoding and decoding. On decode,
  `--max-decoded-length N` limits each contig separately.
- Inspection writes JSON Lines with `header` and `info` per record. `--decode`
  requests additional metadata where supported; it does not verify authenticity.
- Exit status is 0 on success, 2 for usage errors and 1 for file or data errors.
  Check the status before using output: earlier records may have been written
  when a later record fails. Diagnostics go to stderr.

Python callers can use [SeqCodec.encode_fasta and SeqCodec.decode_fasta](../gen_epix/biocodec/seq/base.py)
on a concrete codec class. Use `AdaptiveSeqCodec.decode_fasta` for mixed frames.

## Quick Start

### Single service — browse one app's Swagger (recommended starting point)

```
uv run python run.py api <app_type> mock dict_demo
```

`<app_type>` is one of `commondb`, `casedb`, `seqdb`, or `omopdb`. `mock` bypasses real IdP authentication. `dict_demo` uses in-memory repositories pre-populated with demo data. The app starts with hot-reload enabled.

| App | Port | Swagger | ReDoc |
|-----|------|---------|-------|
| commondb | 8010 | `https://127.0.0.1:8010/docs` | `https://127.0.0.1:8010/redoc` |
| casedb | 8000 | `https://127.0.0.1:8000/docs` | `https://127.0.0.1:8000/redoc` |
| seqdb | 8001 | `https://127.0.0.1:8001/docs` | `https://127.0.0.1:8001/redoc` |
| omopdb | 8002 | `https://127.0.0.1:8002/docs` | `https://127.0.0.1:8002/redoc` |

All API routes are prefixed with `/v1`.

### Multiple services — wired-up platform

```
uv run python run.py api_platform_local_mock_dict_demo
```

Starts OAuth (port 9000), seqdb (8003), and casedb (8000) together. casedb calls seqdb via the OAuth server using client-credentials flow. Does **not** start commondb or omopdb, and does not have hot-reload (servers run as `ServerManager` subprocesses).

### Self-signed certificates

`cert/` exists in the repo, so both commands serve over HTTPS using those certs. Browsers will show an "untrusted certificate" warning — click through it. When hitting endpoints with `curl`, pass `-k` to skip verification.

---

## Subcommand Catalog

### api — start application servers

| Subcommand | Description |
|------------|-------------|
| `api` | Start a single app. Takes `app_type`, `idp_config`, and `dev_repository_config` as arguments. |
| `api_platform_local_mock_dict_demo` | Start the full platform using in-memory dict repositories. |
| `api_platform_local_mock_sa_sql_demo` | Start the full platform using SQLAlchemy SQL repositories. |

(Source: `run.py#L82-L117`)

### env — trigger dependency-injection initialisation

Imports a single app's `env` module, which wires up its DI container. Useful for verifying that an app's environment resolves without starting the server.

`env_casedb` / `env_seqdb` / `env_omopdb` / `env_commondb`

(Source: `run.py#L119-L132`)

### etl — seed data

| Subcommand | Description |
|------------|-------------|
| `etl_load_demo_data` | Load demo seed data into one or all apps. Pass `app_type` (`casedb`, `seqdb`, `omopdb`, `commondb`, or `all`). |

(Source: `run.py#L134-L160`)

### test — run test suites

| Subcommand | Description |
|------------|-------------|
| `test_all` | Unit and integration tests of every app, plus the docs, migration, end-to-end and selected code tests, with coverage HTML/XML reports in `test/output/`. CI entry point (`test_all --include_e2e=False` skips `test/end_to_end`). Performance tests and most of `test/general/code` are excluded. |
| `test_all_incl_performance` | All tests from the repository root, including performance tests. No coverage report. |
| `test_all_unit` | All unit tests across every app; writes HTML/XML coverage reports to `test/output/`. |
| `test_all_integration` | All integration tests across every app. |
| `test_all_performance` | Performance tests in `test/performance` and `test/casedb/performance`. |
| `run_test` | Tests in one or more folders or test files: `run_test <path> [<path> ...]`, or one JSON-encoded list of paths. |

There are no per-app test subcommands. To run one app or scope, give its path to `run_test`, for example `run_test test/casedb/unit`.

(Source: `run.py#L183-L350`)

### other — utilities and tooling

| Subcommand | Description |
|------------|-------------|
| `other_general_run_linters` | Run all linters and write output to `test/output/`. |
| `other_general_run_pylint` | Run pylint alone, with optional error-code filtering. |
| `other_general_run_ruff` | Run the Ruff Google-style docstring check for `gen_epix/transform`. |
| `other_general_run_mypy` | Run mypy alone using repository `mypy.ini` settings. |
| `other_general_analyse_pylint_code_impact` | Analyse relative impact of pylint codes across the codebase. |
| `other_general_generate_uuids` | Generate a grid of UUIDs (benchmarking utility). |
| `other_general_generate_erm_diagrams` | Generate entity-relationship diagrams (Mermaid `.md` and Graphviz `.png`) into `docs/erm/`. Needs the `erm` dependency group: `uv sync --extra server --group erm`, which builds pygraphviz against the system Graphviz headers (`libgraphviz-dev`). |
| `other_casedb_parse_user_journey_from_debug_log` | Parse a debug log into an Excel report and a pickled user-journey object. |
| `other_oauth_server_start` | Start the local OAuth test server. |

---

## Design Notes

### Fire class-as-CLI

The entire file is one class passed to `fire.Fire(Run)`. Every public method becomes a top-level subcommand. Fire automatically parses method parameters from the command line, including type coercion for primitives and enums.

### Lazy imports

`uvicorn`, `pytest`, `subprocess`, and application entrypoint modules are imported inside the relevant methods. The [package initializer](../gen_epix/__init__.py) uses lazy exports rather than eagerly loading all application domains. The separate [startup benchmark harness](./06-Development-Guide.md#startup-benchmark) measures fresh-process readiness without importing `gen_epix` in its parent entrypoint.

### Class-level configuration dictionaries

`APP_URI` and `ETL_ENV` are class-level `dict[AppType, ...]` that centralise per-app settings:

| Dict | What it holds |
|------|---------------|
| `APP_URI` | Uvicorn target string, host, and port for each app |
| `ETL_ENV` | Module root path and ordered list of ETL seed targets per app |

Using `AppType` enum keys means any code that needs to look up an app's configuration does a single dictionary access rather than a series of conditionals.

### Enum-driven app identity with CLI string conversion

CLI arguments arrive as plain strings. The `api()` and `etl_load_demo_data()` methods convert them at the boundary with `AppType[app_type.upper()]`. All internal logic then works with the enum exclusively. This keeps the public interface forgiving (case-insensitive) while the internals stay type-safe.

### Environment bootstrap before app startup

Both `api()` and `etl_load_demo_data()` call `set_env_variables()` as their first substantive action. This single function configures the dynaconf environment variables that every app module reads during initialisation. The pattern ensures dev environment setup happens exactly once, at the CLI boundary, before any application code is imported or executed.

### Conditional SSL

`api()` checks whether `cert/key.pem` and `cert/cert.pem` exist on disk and passes `None` to uvicorn if they do not. SSL is therefore opt-in by file presence — no configuration flag or environment variable is needed.

### Two distinct test invocation strategies

| Strategy | Used by | Why |
|----------|---------|-----|
| `subprocess.run` + `coverage` | `test_all` | Needs coverage instrumentation. Produces HTML and XML reports under `test/output/`. This is the CI entry point. |
| `pytest.main()` (in-process) | Every other `test_*` method | Faster for interactive development; no coverage overhead. |

### Shared default pytest arguments

`DEFAULT_PYTEST_ARGS` is a class-level list appended to by every test method:

```
-s -v  — show stdout, verbose output
-W ignore::DeprecationWarning
-W ignore::pytest.PytestAssertRewriteWarning
-W ignore::sqlalchemy.exc.SAWarning
```

This keeps warning suppression and verbosity consistent without repeating it in each method.

### Test selection by path

Runs of one app, scope or folder go through `run_test` with a path under `test/`, which mirrors the package tree. Examples:

```
run_test test/casedb/unit/services/case
run_test test/seqdb/integration
```

The VS Code launch configurations call `run_test` in the same way.

### Performance and code-quality tests are opt-out

In `test_all`, performance and most `general/code` test paths are commented out with a note. Performance tests run with `test_all_performance`, and code-quality tests run with `run_test test/general/code`. This keeps the default full-suite run fast while still providing easy access to the heavier checks when needed.

### `ALL` fan-out pattern in ETL

`etl_load_demo_data` accepts `AppType.ALL` as the `app_type` argument. When matched, it iterates over `AppTypeSet.ALL.value` and calls the load function for each app in sequence. Single-app calls fall through to the non-looping path below. This avoids duplicating the iteration logic at every call site.

### Section comments as logical grouping

Methods are partitioned under `## api`, `## env`, `## etl`, `## test`, and `## Other` comments. Fire has no native support for subcommand groups, so these comments serve purely as source-level navigation aids.

---

## Evidence Sources

- `run.py#L17-L499`
- `gen_epix/commondb/domain/util.py#L80-L169`

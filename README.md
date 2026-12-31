![Gen-EpiX Logo](./docs/assets/gen-epix_logo_full.svg)

[![tests](https://github.com/RIVM-bioinformatics/gen-epix-api/actions/workflows/main.yml/badge.svg)](https://github.com/RIVM-bioinformatics/gen-epix-api/actions/workflows/main.yml) [![sonarqube](https://sonarcloud.io/api/project_badges/measure?project=RIVM-bioinformatics_gen-epix-api&metric=alert_status&token=2b7eb8082cf1e05fb2fd03714413c6e5f8f4b74c)](https://sonarcloud.io/dashboard?id=RIVM-bioinformatics_gen-epix-api) [![coverage](https://sonarcloud.io/api/project_badges/measure?project=RIVM-bioinformatics_gen-epix-api&metric=coverage&token=2b7eb8082cf1e05fb2fd03714413c6e5f8f4b74c)](https://sonarcloud.io/dashboard?id=RIVM-bioinformatics_gen-epix-api)

---

# Gen-EpiX: Genomic Epidemiology platform for disease X (beta version)

Gen-EpiX is a platform for visualizing and analyzing genomic epidemiology data. It has fine-grained access controls for collaboration between multiple organizations.

The platform is currently at the beta release stage and as such not yet usable for production. We are currently working to get the platform released, for use in the Netherlands as the official national platform for laboratory-based surveillance of infectious diseases. Feel free to contact us <a href="mailto:ivo.van.walle@rivm.nl">here</a> if you are interested.

A guide for contributors can be found [here](docs/00-Index.md)

This repository contains the code for the backend and is one of several that together comprise the platform.

## Architecture and Project Structure

Gen-EpiX is a multi-service backend. Each service runs as its own FastAPI app with a dedicated database and a consistent hexagonal layout (api/domain/services/repositories/policies/config). Core entrypoints are in `run.py` (service startup, ETL, tests) and `etl.py` (data loading). Shared functionality lives under `gen_epix/biocodec`, `gen_epix/fastapp`, `gen_epix/filter`, and `gen_epix/transform`. The biocodec package provides sequence compression and inspection used by SeqDB.

Services:

| Service | Port | Layer | Description |
|---------|------|-------|-------------|
| `CASEDB` | 8000 | Gold | Case management and epidemiological analysis. Handles case search, filtering, signal detection, and visualization. |
| `SEQDB` | 8001 | Silver | Genetic sequence data and phylogenetic tree computation. Enables genetic similarity searches linked to cases. |
| `OMOPDB` | 8002 | Silver | Normalized patient/subject data compliant with OMOP Common Data Model. |

Supporting modules:

- `COMMONDB` (port 8010): Shared resources (users, organizations, authentication). Handles fine-grained access control (ABAC/RBAC).
- `FASTAPP`: Shared FastAPI utilities and common functionality across all services.

Shared API surface across services: each service mounts the COMMONDB routers (auth, rbac, organization, system) via `create_fast_api` → `create_routers` → `fast_api.include_router(...)`, so `/api/v1/organization/*` and related endpoints are available on CASEDB, SEQDB, and OMOPDB.

Project tree (trimmed to the main structure):

```
.
├── gen_epix
│   ├── commondb/                  # shared users, orgs, and cross-service resources
│   │   ├── api/                   # FastAPI endpoints and HTTP models
│   │   ├── domain/                # business models, commands, and policies
│   │   ├── services/              # application orchestration and CRUD flows
│   │   ├── repositories/          # data access (SQLAlchemy or in-memory)
│   │   ├── policies/              # ABAC and RBAC policy logic
│   │   ├── config/                # service settings and Dynaconf config
│   │   └── app.py                 # FastAPI app object
│   ├── casedb/, omopdb/, seqdb/   # other service modules with the same layout
│   │   ├── api/
│   │   ├── domain/
│   │   ├── services/
│   │   ├── repositories/
│   │   ├── policies/
│   │   ├── config/
│   │   └── app.py
│   ├── biocodec/                  # shared sequence codecs and metadata
│   ├── fastapp/                   # shared FastAPI utilities and base wiring
│   ├── filter/                    # shared filtering utilities
│   └── transform/                 # shared transformation utilities
├── config/                        # global Dynaconf and identity provider configuration
├── docs/                          # documentation and assets
├── test/                          # unit, integration, and end-to-end tests
├── run.py                         # CLI entrypoint for API, ETL, and tests
└── etl.py                         # ETL entry script
```

## Key Features

- **Visualisation**: Visualize cases by time, place, person and also by genome through a phylogenetic tree coupled to the cases.
- **Fine-grained access**: Give different organizations different access rights per disease, down to individual variables. Organizations can manage access of their own users by themselves.
- **Search**: Search and filter cases, including on genetic similarity.
- **Signal detection**: Detect, define and share sets of cases, signals and outbreaks. Detection can be manual through the web application, or through your own algorithm using the API.
- **Disease X**: Any disease and corresponding analysis variables can be added.
- **Data**: Adheres to the Medallion data architecture design pattern. The silver layer consists of normalized and standardized patient or subject data compliant with the [OMOP Common Data Model](https://www.ohdsi.org/data-standardization), and a dedicated database for genetic sequence data and computation of phylogenetic trees. The gold layer consists of case data ready for analysis in the form of a single row of data per case.
- **Tech**: OpenAPI compliant API, deployable on cloud or on-premise, support for multiple authentication providers. Python/FastAPI backend and default TypeScript/React frontend available from gen-epix-web.

## Deliberately not in scope

- **Disease-specific knowledge**: Every organization has their own variables that are important for analysis, as well as their own bioinformatics to process genetic sequence data. We therefore avoided any disease-specific code both for the generation of these data and for the analysis variables that can be defined. Only the results are stored.
- **Collaboration-specific knowledge**: Every collaboration or country (e.g. for public health surveillance of diseases) has their own specifics in terms of access rights and any relevant geographic regions. We therefore avoided any country-specific code, both for the type of organizations that have access, and for any geographic data.

---

# Installation

1. Install ODBC development headers:

   ```console
   # Linux
   sudo apt-get update
   sudo apt-get install -y unixodbc-dev
   ```

2. Install the project and development dependencies with uv:

   ```console
   uv sync --extra server
   ```

   This creates a project-local `.venv` using the pinned dependencies in `uv.lock`.
   The `dev` dependency group is installed by default. If your platform requires
   building pyodbc from source, use:

   ```console
   uv sync --extra server --no-binary-package pyodbc
   ```

   **Some hardware architectures (especially Apple M1/M2/M3 chips) require pyodbc to be compiled from source for compatibility.**

   When installing Gen-EpiX as a package into another project instead, use `pip install "gen-epix[server]"` to run or compose an application, or plain `pip install gen-epix` to only call the applications through the remote clients.

**SSL Certificate Setup**

1. Install mkcert:

   ```console
   # Linux
   sudo apt install mkcert
   
   # macOS
   brew install mkcert
   ```

2. Generate certificates:

   ```console
   mkcert -install
   mkcert -key-file key.pem -cert-file cert.pem localhost 127.0.0.1
   ```

3. Copy the generated files:

   ```console
   cp key.pem cert.pem /path/to/project/cert/
   ```

4. For WSL users: Run the commands in Windows PowerShell and copy files to both the project cert directory and your WSL home directory.

## (Optional) Install graphify for codebase Q&A

This repo can be explored as a knowledge graph via the `graphify` agent skill (see
`graphify-out/` for a prebuilt graph). Install the CLI with:

```bash
pipx install graphifyy

# alternatives:
# uv tool install graphifyy
# pip install graphifyy     (may need PATH setup, see troubleshooting)
```

Then run `/graphify` in Copilot Chat, or `graphify query "<question>"` from a terminal, to
build or query the graph.

---

## Usage

### Starting the API

#### 1. Run the tests

```console
uv run python run.py test_all
```

#### 2. Run the application

```console
uv run python run.py <command> <service> <idp_config> <repository_config>
```

- `command`: Entry point to run (e.g., `api`).
- `service`: `CASEDB`, `SEQDB`, `OMOPDB`, or `COMMONDB`.
- `idp_config`: `IDPS` or `MOCK`.
- `repository_config`: `DICT_DEMO`, `SA_SQLITE_DEMO`, or `SA_SQL`.

---

### Example

```console
uv run python run.py api casedb none dict_demo
```

See other examples in [.vscode/launch.json](.vscode/launch.json)

See other examples in [.vscode/launch.json](.vscode/launch.json)

| ![Example documentation screenshot](https://github.com/RIVM-bioinformatics/gen-epix-api/blob/main/docs/assets/example_docs.png?raw=true) |
|:--:|

### Implementation Details

Go here for a more in depth exploration of specific parts of the application, see the following:
- Use [run.py](docs/06a-CLI-Reference.md) for project operations and [biocodec](docs/06a-CLI-Reference.md#biocodec) for sequence files.
- [fastapp](docs/02a-Fastapp-Framework.md) is the reusable framework that every Gen-EpiX app is built on.
- [app creation](docs/08a-App-Composition-Walkthrough.md) traces every component that participates in building the COMMONDB FastAPI application.

The domain models are explained in depth in the entity-relationship diagrams in [`docs/erm/`](docs/erm/), one per
database (relationships only) with a detailed version (with fields), and one per service type (for example
`seqdb.seq.md`):

- casedb: [overview](docs/erm/casedb.md), [detailed](docs/erm/casedb.detailed.md)
- commondb: [overview](docs/erm/commondb.md), [detailed](docs/erm/commondb.detailed.md)
- omopdb: [overview](docs/erm/omopdb.md), [detailed](docs/erm/omopdb.detailed.md)
- seqdb: [overview](docs/erm/seqdb.md), [detailed](docs/erm/seqdb.detailed.md)

---

### Authenticated client

`pip install gen-epix-api` is enough to talk to a running CASEDB, SEQDB, OMOPDB or COMMONDB service.
`create_client` reads its settings from `<APP>_*` environment variables (or a `.env` file) and
authenticates with the OAuth2 client-credentials flow of a functional user:

```python
from gen_epix import AppType, create_client, seqdb_command
from gen_epix.fastapp import CrudOperation

client = create_client(AppType.SEQDB)  # or "seqdb"
loci = client.handle(seqdb_command.LocusCrudCommand(operation=CrudOperation.READ_ALL))
```

The full guide — all settings, how tokens are fetched and renewed, using your own token, retry
policies and troubleshooting — is the documentation of the `gen_epix.commondb.client_factory` module:
`python -c "import gen_epix.commondb.client_factory as m; help(m)"`.

## Dependencies

Gen-EpiX relies on several Python packages to provide its functionality:

**Core Dependencies**

- [`fastapi`](https://fastapi.tiangolo.com) - Modern, high-performance web framework
- [`sqlalchemy`](https://www.sqlalchemy.org) - SQL toolkit and Object-Relational Mapping (ORM) library
- [`pydantic`](https://docs.pydantic.dev) - Data validation and settings management
- [`biopython`](https://biopython.org) - Tools for computational molecular biology

**Database Connectors**

- [`pyodbc`](https://github.com/mkleehammer/pyodbc) - ODBC database adapter

**Development Tools**

- [`pytest`](https://docs.pytest.org) - Testing framework
- [`Ruff`](https://docs.astral.sh/ruff/) - Formatter, import sorter, and linter
- [`pylint`](https://pylint.org) - Static code analyzer
- [`mypy`](https://mypy.readthedocs.io) - Static type checker

For a complete list of dependencies, refer to:

- [pyproject.toml](pyproject.toml) - Runtime dependencies, server extra, and development group
- [uv.lock](uv.lock) - Locked dependency resolution

**Python Version**
Gen-EpiX requires Python 3.14 or higher.

## Funding

This work was funded by the European Union under the EU4Health Programme (EU4H), project IDs 101102070 (UNITED4Surveillance) and 101113520 (NLWGSHERA2).

![EU Funding Logo](./docs/assets/cofunded_EU_logo.png)

*Disclaimer: Funded by the European Union. Views and opinions expressed are however those of the author(s) only and do not necessarily reflect those of the European Union or Health and Digital Executive Agency. Neither the European Union nor the granting authority can be held responsible for them.*

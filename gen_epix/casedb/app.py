"""Compose and expose the configured casedb FastAPI application.

This module forms the transport boundary around the application assembled by
``AppComposer``. It loads casedb configuration, composes repositories, services,
and policies, then passes the resulting application to the shared FastAPI factory.
The factory mounts the casedb and shared routers under the configured API prefix
and configures middleware, lifespan logging, exception handling, and OpenAPI.

Importing this module performs that configuration and composition eagerly. It
therefore initializes configured repositories and services, registers roles and
policies, creates authentication dependencies, and constructs ``FAST_API``. The
``app`` alias exposes the same FastAPI instance for compatible startup imports.
"""

# Pylint flags repeated app-specific FastAPI composition; keep each app entry point explicit.
# pylint: disable=duplicate-code

from gen_epix.casedb.api.router import create_routers
from gen_epix.casedb.config import CasedbAppCfg
from gen_epix.casedb.domain import enum
from gen_epix.casedb.env import AppComposer
from gen_epix.commondb.app_setup import create_fast_api
from gen_epix.util import get_package_version

# Data for openAPI schema
SCHEMA_KWARGS = {
    "title": "Gen-EpiX casedb",
    "summary": "Genomic Epidemiology platform for disease X, casedb app",
    "description": "The casedb app manages data of cases of a disease.",
    "version": get_package_version(),
    "contact": {
        "name": "RIVM CIb IDS bioinformatics group",
        "url": "https://github.com/RIVM-bioinformatics/gen-epix-api",
        "email": "ids-bioinformatics@rivm.nl",
    },
    "license_info": {
        "name": "European Union Public Licence Version 1.2",
        "identifier": "EUPL-1.2",
    },
}

# Get configuration data and environment
APP_CFG = CasedbAppCfg()
APP_COMPOSER = AppComposer(APP_CFG)

# Create fastapi
FAST_API = create_fast_api(
    app=APP_COMPOSER.app,
    create_routers_fn=create_routers,
    setup_logger=APP_CFG.setup_logger,
    api_logger=APP_CFG.api_logger,
    debug=APP_CFG.cfg["app"]["debug"],
    update_openapi_schema=True,
    update_openapi_kwargs={
        "get_openapi_kwargs": SCHEMA_KWARGS,
        "fix_schema": True,
        "auth_service": APP_COMPOSER.services[enum.ServiceType.AUTH],
    },
)

# TODO: app variable added for backwards compatibility with startup code that imports "app". Remove once that code is updated as well.
app = FAST_API

"""Register seqdb models and commands in the application domain."""

# Pylint flags repeated per-domain metadata registration; keep each domain independent.
# pylint: disable=duplicate-code

from gen_epix.commondb.domain.util import register_domain_entities
from gen_epix.fastapp import Domain
from gen_epix.seqdb.domain.command import COMMANDS_BY_SERVICE_TYPE, COMMON_COMMAND_MAP
from gen_epix.seqdb.domain.model import (
    COMMON_MODEL_MAP,
    SORTED_MODELS_BY_SERVICE_TYPE,
    SORTED_SERVICE_TYPES,
)

DOMAIN = Domain("seqdb")

register_domain_entities(
    DOMAIN,
    SORTED_SERVICE_TYPES,
    SORTED_MODELS_BY_SERVICE_TYPE,  # type: ignore[arg-type]
    COMMANDS_BY_SERVICE_TYPE,  # type: ignore[arg-type]
    common_model_map=COMMON_MODEL_MAP,
    common_command_map=COMMON_COMMAND_MAP,
    set_schema_to_service_type=True,
)

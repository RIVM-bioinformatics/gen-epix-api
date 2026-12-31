"""Handle CRUD operations for tree-algorithm-class entities.

This is a simple metadata entity with no ABAC restrictions.
"""

from uuid import UUID

from gen_epix.casedb.domain import command, model
from gen_epix.casedb.services.case.base import BaseCaseService


def case_service_crud_tree_algorithm_class(
    self: BaseCaseService, cmd: command.TreeAlgorithmClassCrudCommand
) -> (
    list[model.TreeAlgorithmClass]
    | model.TreeAlgorithmClass
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """Handle CRUD operations for TreeAlgorithmClass entities."""
    # TreeAlgorithmClass entities have no ABAC restrictions - use direct crud
    return self.crud(cmd)  # type: ignore[return-value]

"""Define the casedb projection of seqdb phylogenetic trees.

The module provides the non-persisted tree representation returned to casedb,
linking tree and genetic-distance protocol metadata to leaves and profiles.
"""

# pylint: disable=too-few-public-methods
# This module defines base classes, methods are added later
from typing import ClassVar
from uuid import UUID

from pydantic import Field

from gen_epix.casedb.domain import enum
from gen_epix.casedb.domain.model.case.ref_data import (
    GeneticDistanceProtocol,
    TreeAlgorithm,
)
from gen_epix.commondb.domain.model.base import Model
from gen_epix.fastapp.domain import Entity


class PhylogeneticTree(Model):
    """Represents a non-persisted phylogenetic tree and its leaf metadata."""

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="phylogenetic_trees",
        persistable=False,
    )
    tree_algorithm_id: UUID | None = Field(
        default=None, description="The ID of the tree algorithm. FOREIGN KEY"
    )
    tree_algorithm: TreeAlgorithm | None = Field(
        default=None, description="The tree algorithm"
    )
    tree_algorithm_code: enum.TreeAlgorithmType = Field(
        description="The tree algorithm"
    )
    protocol_id: UUID | None = Field(
        default=None, description="The ID of the genetic distance protocol. FOREIGN KEY"
    )
    protocol: GeneticDistanceProtocol | None = Field(
        default=None, description="The genetic distance protocol"
    )
    leaf_ids: list[UUID] | None = Field(
        default=None,
        description="The list of unique identifiers of the leaves of the phylogenetic tree. These can be different from the profile IDs.",
    )
    profile_ids: list[UUID] | None = Field(
        default=None,
        description="The list of unique identifiers of the profile of each leaf of the phylogenetic tree.",
    )
    qc_excluded_profile_ids: list[UUID] = Field(
        default_factory=list,
        description="Profile IDs excluded by quality control, in request order. These remain profile IDs even when leaves use case IDs.",
    )
    newick_repr: str = Field(
        description="The Newick representation of the phylogenetic tree."
    )

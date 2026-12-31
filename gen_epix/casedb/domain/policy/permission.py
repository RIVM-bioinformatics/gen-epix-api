"""Define Casedb role permissions and their shared-role mappings."""

from enum import Enum
from typing import ClassVar

from gen_epix.casedb.domain import command
from gen_epix.casedb.domain.enum import Role
from gen_epix.commondb.domain.enum import Role as CommonRole
from gen_epix.commondb.domain.policy import PermissionManager as CommonPermissionManager
from gen_epix.fastapp import Command, PermissionTypeSet
from gen_epix.fastapp.services.rbac import BaseRbacService


class PermissionManager(CommonPermissionManager):
    # Pylint flags per-domain role maps; each app has its own role and command classes.
    # pylint: disable=duplicate-code
    """Encapsulates Casedb role inheritance and command permission expansion.

    The class maps shared Commondb roles and commands into their Casedb
    counterparts, adds domain-specific permissions, and exposes the expanded
    role permissions consumed by RBAC services.
    """

    COMMON_ROLE_ENUM_MAP = {x: Role[x.name] for x in CommonRole}

    EXTRA_ROLE_SET_MAP = {}

    COMMON_ROLE_PERMISSION_SETS = (
        CommonPermissionManager.map_from_common_role_permission_sets(
            COMMON_ROLE_ENUM_MAP, command.COMMON_COMMAND_MAP
        )
    )

    ROLE_PERMISSION_SETS: ClassVar[
        dict[Enum, set[tuple[type[Command], PermissionTypeSet]]]
    ] = {
        # TODO: remove UPDATE from association objects that do not have properties of their own such as CaseTypeSetMember
        Role.APP_ADMIN: COMMON_ROLE_PERMISSION_SETS[Role.APP_ADMIN]
        | {
            # case
            (command.CaseSetCrudCommand, PermissionTypeSet.C),
            (
                command.CaseCrudCommand,
                PermissionTypeSet.C,
            ),  # Other users can only use dedicated command
            (command.UpdateCaseCreatedInDataCollectionCommand, PermissionTypeSet.E),
            (
                command.CaseIdentifierCrudCommand,
                PermissionTypeSet.C,
            ),  # Other users can only use dedicated command
            (command.CaseTypeCrudCommand, PermissionTypeSet.D),
            (command.CaseSetCategoryCrudCommand, PermissionTypeSet.CU),
            (command.CaseSetStatusCrudCommand, PermissionTypeSet.CU),
            (command.CaseTypeSetCategoryCrudCommand, PermissionTypeSet.D),
            (command.CaseTypeSetCrudCommand, PermissionTypeSet.D),
            (
                command.DataCollectionSetDataCollectionUpdateAssociationCommand,
                PermissionTypeSet.E,
            ),
            # case with impact on abac
            # Create/update has no impact on abac
            (command.CaseTypeSetMemberCrudCommand, PermissionTypeSet.CUD),
            (command.CaseTypeSetCaseTypeUpdateAssociationCommand, PermissionTypeSet.E),
            (
                command.ColSetCrudCommand,
                PermissionTypeSet.D,
            ),  # Create/update has no impact on abac
            (command.ColSetMemberCrudCommand, PermissionTypeSet.CUD),
            (
                command.ColSetColUpdateAssociationCommand,
                PermissionTypeSet.E,
            ),
            # retrieve
            (
                command.RetrieveCaseOmopdbCohortTracesByCaseTypeCommand,
                PermissionTypeSet.E,
            ),
            # abac
            (command.OrganizationAccessCasePolicyCrudCommand, PermissionTypeSet.CUD),
            (
                command.OrganizationShareCasePolicyCrudCommand,
                PermissionTypeSet.CUD,
            ),
        },
        Role.REFDATA_ADMIN: COMMON_ROLE_PERMISSION_SETS[Role.REFDATA_ADMIN]
        | {
            # case
            (command.GeneticDistanceProtocolCrudCommand, PermissionTypeSet.CRU),
            (command.CaseSetCategoryCrudCommand, PermissionTypeSet.R),
            (command.ColCrudCommand, PermissionTypeSet.CRU),
            (command.CaseTypeCrudCommand, PermissionTypeSet.CRU),
            (command.DimCrudCommand, PermissionTypeSet.CRU),
            (command.CaseTypeSetCategoryCrudCommand, PermissionTypeSet.CRU),
            (
                command.CaseTypeSetCrudCommand,
                PermissionTypeSet.CRU,
            ),  # Create/update has no impact on abac
            (command.ColSetMemberCrudCommand, PermissionTypeSet.R),
            (command.CaseTypeSetMemberCrudCommand, PermissionTypeSet.R),
            (
                command.ColSetCrudCommand,
                PermissionTypeSet.CRU,
            ),  # Create/update has no impact on abac
            (command.RefColCrudCommand, PermissionTypeSet.CRU),
            (command.RefDimCrudCommand, PermissionTypeSet.CRU),
            # ontology
            (command.ConceptCrudCommand, PermissionTypeSet.CRU),
            (command.ConceptSetCrudCommand, PermissionTypeSet.CRU),
            (command.ConceptRelationCrudCommand, PermissionTypeSet.CRU),
            (command.DiseaseCrudCommand, PermissionTypeSet.CRU),
            (
                command.DiseaseEtiologicalAgentUpdateAssociationCommand,
                PermissionTypeSet.E,
            ),
            (command.EtiologicalAgentCrudCommand, PermissionTypeSet.CRU),
            (command.EtiologyCrudCommand, PermissionTypeSet.CRU),
            (command.RegionCrudCommand, PermissionTypeSet.CRU),
            (command.RegionRelationCrudCommand, PermissionTypeSet.CRU),
            (command.RegionSetCrudCommand, PermissionTypeSet.CRU),
            (command.RegionSetShapeCrudCommand, PermissionTypeSet.CRUD),
            (command.TreeAlgorithmClassCrudCommand, PermissionTypeSet.CRU),
            (command.TreeAlgorithmCrudCommand, PermissionTypeSet.CRU),
        },
        Role.ORG_ADMIN: COMMON_ROLE_PERMISSION_SETS[Role.ORG_ADMIN]
        | {
            # abac
            (command.UserAccessCasePolicyCrudCommand, PermissionTypeSet.CUD),
            (command.UserShareCasePolicyCrudCommand, PermissionTypeSet.CUD),
        },
        Role.ORG_USER: COMMON_ROLE_PERMISSION_SETS[Role.ORG_USER]
        | {
            (command.RetrieveSeqDistancesByCasesCommand, PermissionTypeSet.E),
            # case
            (command.CaseDataCollectionLinkCrudCommand, PermissionTypeSet.CRUD),
            (command.CaseSetCategoryCrudCommand, PermissionTypeSet.R),
            (command.CaseSetCrudCommand, PermissionTypeSet.RUD),
            (command.CaseSetDataCollectionLinkCrudCommand, PermissionTypeSet.CRUD),
            (command.CaseSetMemberCrudCommand, PermissionTypeSet.CRUD),
            (command.CaseSetStatusCrudCommand, PermissionTypeSet.R),
            (command.ColCrudCommand, PermissionTypeSet.R),
            (command.ColSetCrudCommand, PermissionTypeSet.R),
            (command.ColSetMemberCrudCommand, PermissionTypeSet.R),
            (command.CaseTypeCrudCommand, PermissionTypeSet.R),
            (command.DimCrudCommand, PermissionTypeSet.R),
            (command.CaseTypeSetCategoryCrudCommand, PermissionTypeSet.R),
            (command.CaseTypeSetCrudCommand, PermissionTypeSet.R),
            (command.CaseTypeSetMemberCrudCommand, PermissionTypeSet.R),
            (command.RefColCrudCommand, PermissionTypeSet.R),
            (command.CreateCaseSetCommand, PermissionTypeSet.E),
            (command.CreateFileForReadSetCommand, PermissionTypeSet.E),
            (command.CreateFileForSeqCommand, PermissionTypeSet.E),
            (command.RefDimCrudCommand, PermissionTypeSet.R),
            (command.GeneticDistanceProtocolCrudCommand, PermissionTypeSet.R),
            (command.RegionRelationCrudCommand, PermissionTypeSet.R),
            (command.RetrieveProtocolsCommand, PermissionTypeSet.E),
            (command.RetrieveCaseRightsCommand, PermissionTypeSet.E),
            (command.RetrieveCaseSetRightsCommand, PermissionTypeSet.E),
            (command.RetrieveCaseSetStatsCommand, PermissionTypeSet.E),
            (command.RetrieveCaseTypeStatsCommand, PermissionTypeSet.E),
            (command.RetrieveCasesByIdCommand, PermissionTypeSet.E),
            (command.RetrieveIsOwnCasesCommand, PermissionTypeSet.E),
            (command.RetrieveCasesByQueryCommand, PermissionTypeSet.E),
            (command.RetrieveCompleteCaseTypeCommand, PermissionTypeSet.E),
            (command.TreeAlgorithmClassCrudCommand, PermissionTypeSet.R),
            (command.TreeAlgorithmCrudCommand, PermissionTypeSet.R),
            (command.UploadCasesCommand, PermissionTypeSet.E),
            # ontology
            (command.ConceptCrudCommand, PermissionTypeSet.R),
            (command.ConceptSetCrudCommand, PermissionTypeSet.R),
            (command.DiseaseCrudCommand, PermissionTypeSet.R),
            (command.EtiologicalAgentCrudCommand, PermissionTypeSet.R),
            (command.EtiologyCrudCommand, PermissionTypeSet.R),
            (command.RegionSetCrudCommand, PermissionTypeSet.R),
            (command.RegionSetShapeCrudCommand, PermissionTypeSet.R),
            (command.RegionCrudCommand, PermissionTypeSet.R),
            # abac
            (command.OrganizationAccessCasePolicyCrudCommand, PermissionTypeSet.R),
            (command.OrganizationShareCasePolicyCrudCommand, PermissionTypeSet.R),
            (command.UserAccessCasePolicyCrudCommand, PermissionTypeSet.R),
            (command.UserShareCasePolicyCrudCommand, PermissionTypeSet.R),
            # seq
            (command.RetrieveGeneticSequenceFastaByCaseCommand, PermissionTypeSet.E),
            (command.RetrievePhylogeneticTreeByCasesCommand, PermissionTypeSet.E),
            (command.RetrievePhylogeneticTreeByProfilesCommand, PermissionTypeSet.E),
            (command.RetrieveSimilarCasesCommand, PermissionTypeSet.E),
        },
        Role.GUEST: COMMON_ROLE_PERMISSION_SETS[Role.GUEST]
        | {(command.RetrieveRefDataAccessCommand, PermissionTypeSet.E)},
    }

    ROLE_HIERARCHY = CommonPermissionManager.map_from_common_role_hierarchy(
        COMMON_ROLE_ENUM_MAP
    )

    ROLE_PERMISSIONS = BaseRbacService.expand_hierarchical_role_permissions(
        ROLE_HIERARCHY,
        ROLE_PERMISSION_SETS,  # type: ignore[arg-type]
    )

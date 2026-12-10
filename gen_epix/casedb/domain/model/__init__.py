"""Expose and organize casedb and shared domain models for registration.

ABAC exports describe case-policy records and effective rights. Case exports cover
reference metadata, operational records, queries, rights, statistics, and uploads;
geographic and ontology exports provide reference models, and the seqdb export
provides phylogenetic trees. Shared commondb and FastApp exports provide common
identity, organization, system, upload, authentication, and model metadata types.

The package builds service-ordered model groups, shared model substitutions, and
stored-model field properties. Importing it completes stored-field metadata and
adds inherited documentation to casedb-specific model classes.
"""

# pylint: disable=useless-import-alias
from gen_epix import fastapp
from gen_epix.casedb.domain import enum
from gen_epix.casedb.domain.model.abac import CaseAbac as CaseAbac
from gen_epix.casedb.domain.model.abac import CaseTypeAccessAbac as CaseTypeAccessAbac
from gen_epix.casedb.domain.model.abac import CaseTypeShareAbac as CaseTypeShareAbac
from gen_epix.casedb.domain.model.abac import (
    OrganizationAccessCasePolicy as OrganizationAccessCasePolicy,
)
from gen_epix.casedb.domain.model.abac import (
    OrganizationAdminPolicy as OrganizationAdminPolicy,
)
from gen_epix.casedb.domain.model.abac import (
    OrganizationShareCasePolicy as OrganizationShareCasePolicy,
)
from gen_epix.casedb.domain.model.abac import (
    UserAccessCasePolicy as UserAccessCasePolicy,
)
from gen_epix.casedb.domain.model.abac import UserShareCasePolicy as UserShareCasePolicy
from gen_epix.casedb.domain.model.case import BaseCaseRights as BaseCaseRights
from gen_epix.casedb.domain.model.case import Case as Case
from gen_epix.casedb.domain.model.case import CaseBatchForUpload as CaseBatchForUpload
from gen_epix.casedb.domain.model.case import (
    CaseBatchUploadResult as CaseBatchUploadResult,
)
from gen_epix.casedb.domain.model.case import (
    CaseDataCollectionLink as CaseDataCollectionLink,
)
from gen_epix.casedb.domain.model.case import CaseDataIssue as CaseDataIssue
from gen_epix.casedb.domain.model.case import CaseForUpload as CaseForUpload
from gen_epix.casedb.domain.model.case import CaseIdentifier as CaseIdentifier
from gen_epix.casedb.domain.model.case import (
    CaseOmopdbCohortTrace as CaseOmopdbCohortTrace,
)
from gen_epix.casedb.domain.model.case import CaseQuery as CaseQuery
from gen_epix.casedb.domain.model.case import CaseQueryResult as CaseQueryResult
from gen_epix.casedb.domain.model.case import CaseRights as CaseRights
from gen_epix.casedb.domain.model.case import CaseSeqDistance as CaseSeqDistance
from gen_epix.casedb.domain.model.case import CaseSet as CaseSet
from gen_epix.casedb.domain.model.case import CaseSetCategory as CaseSetCategory
from gen_epix.casedb.domain.model.case import (
    CaseSetDataCollectionLink as CaseSetDataCollectionLink,
)
from gen_epix.casedb.domain.model.case import CaseSetMember as CaseSetMember
from gen_epix.casedb.domain.model.case import CaseSetQuery as CaseSetQuery
from gen_epix.casedb.domain.model.case import CaseSetRights as CaseSetRights
from gen_epix.casedb.domain.model.case import CaseSetStatus as CaseSetStatus
from gen_epix.casedb.domain.model.case import CaseStats as CaseStats
from gen_epix.casedb.domain.model.case import CaseType as CaseType
from gen_epix.casedb.domain.model.case import CaseTypeProps as CaseTypeProps
from gen_epix.casedb.domain.model.case import CaseTypeSet as CaseTypeSet
from gen_epix.casedb.domain.model.case import CaseTypeSetCategory as CaseTypeSetCategory
from gen_epix.casedb.domain.model.case import CaseTypeSetMember as CaseTypeSetMember
from gen_epix.casedb.domain.model.case import CaseUploadResult as CaseUploadResult
from gen_epix.casedb.domain.model.case import Col as Col
from gen_epix.casedb.domain.model.case import ColSet as ColSet
from gen_epix.casedb.domain.model.case import ColSetMember as ColSetMember
from gen_epix.casedb.domain.model.case import Dim as Dim
from gen_epix.casedb.domain.model.case import (
    GeneticDistanceProtocol as GeneticDistanceProtocol,
)
from gen_epix.casedb.domain.model.case import ReadSetForUpload as ReadSetForUpload
from gen_epix.casedb.domain.model.case import RefCol as RefCol
from gen_epix.casedb.domain.model.case import RefDataAccess as RefDataAccess
from gen_epix.casedb.domain.model.case import RefDim as RefDim
from gen_epix.casedb.domain.model.case import SeqForUpload as SeqForUpload
from gen_epix.casedb.domain.model.case import SimilarCase as SimilarCase
from gen_epix.casedb.domain.model.case import TreeAlgorithm as TreeAlgorithm
from gen_epix.casedb.domain.model.case import TreeAlgorithmClass as TreeAlgorithmClass
from gen_epix.casedb.domain.model.case.complete_case_type import (
    CompleteCaseType as CompleteCaseType,
)
from gen_epix.casedb.domain.model.geo import Region as Region
from gen_epix.casedb.domain.model.geo import RegionRelation as RegionRelation
from gen_epix.casedb.domain.model.geo import RegionSet as RegionSet
from gen_epix.casedb.domain.model.geo import RegionSetShape as RegionSetShape
from gen_epix.casedb.domain.model.ontology import Concept as Concept
from gen_epix.casedb.domain.model.ontology import ConceptRelation as ConceptRelation
from gen_epix.casedb.domain.model.ontology import ConceptSet as ConceptSet
from gen_epix.casedb.domain.model.ontology import Disease as Disease
from gen_epix.casedb.domain.model.ontology import EtiologicalAgent as EtiologicalAgent
from gen_epix.casedb.domain.model.ontology import Etiology as Etiology
from gen_epix.casedb.domain.model.seqdb import PhylogeneticTree as PhylogeneticTree
from gen_epix.commondb.domain import enum as common_enum
from gen_epix.commondb.domain.model import (
    SORTED_MODELS_BY_SERVICE_TYPE as _COMMON_SORTED_MODELS_BY_SERVICE_TYPE,
)
from gen_epix.commondb.domain.model import BaseIdentifier as BaseIdentifier
from gen_epix.commondb.domain.model import Contact as Contact
from gen_epix.commondb.domain.model import DataCollection as DataCollection
from gen_epix.commondb.domain.model import DataCollectionSet as DataCollectionSet
from gen_epix.commondb.domain.model import (
    DataCollectionSetMember as DataCollectionSetMember,
)
from gen_epix.commondb.domain.model import IdentifierIssuer as IdentifierIssuer
from gen_epix.commondb.domain.model import Model as Model
from gen_epix.commondb.domain.model import Organization as Organization
from gen_epix.commondb.domain.model import (
    OrganizationIdentifierIssuerLink as OrganizationIdentifierIssuerLink,
)
from gen_epix.commondb.domain.model import OrganizationSet as OrganizationSet
from gen_epix.commondb.domain.model import (
    OrganizationSetMember as OrganizationSetMember,
)
from gen_epix.commondb.domain.model import Outage as Outage
from gen_epix.commondb.domain.model import Site as Site
from gen_epix.commondb.domain.model import User as User
from gen_epix.commondb.domain.model import UserInvitation as UserInvitation
from gen_epix.commondb.domain.model import (
    UserInvitationConstraints as UserInvitationConstraints,
)
from gen_epix.commondb.domain.model import UserNameEmail as UserNameEmail
from gen_epix.commondb.domain.model.upload import UploadResult as UploadResult
from gen_epix.commondb.domain.util import complete_stored_model_field_props
from gen_epix.fastapp.model import ModelFieldProps
from gen_epix.fastapp.services.auth import IdentityProvider as IdentityProvider
from gen_epix.fastapp.services.auth import IDPUser as IDPUser
from gen_epix.util import add_parent_class_docs

# List up model classes per service and sorted according to links topology
SORTED_MODELS_BY_SERVICE_TYPE: dict[enum.ServiceType, list[type[fastapp.Model]]] = (
    {  # pyright: ignore[reportAssignmentType]
        # Common models
        enum.ServiceType.AUTH: list(
            _COMMON_SORTED_MODELS_BY_SERVICE_TYPE[common_enum.ServiceType.AUTH]
        ),
        enum.ServiceType.SYSTEM: list(
            _COMMON_SORTED_MODELS_BY_SERVICE_TYPE[common_enum.ServiceType.SYSTEM]
        ),
        enum.ServiceType.RBAC: list(
            _COMMON_SORTED_MODELS_BY_SERVICE_TYPE[common_enum.ServiceType.RBAC]
        ),
        enum.ServiceType.ORGANIZATION: list(
            _COMMON_SORTED_MODELS_BY_SERVICE_TYPE[common_enum.ServiceType.ORGANIZATION]
        ),
        # Specific models
        enum.ServiceType.ONTOLOGY: [
            ConceptSet,
            Concept,
            ConceptRelation,
            Disease,
            EtiologicalAgent,
            Etiology,
        ],
        enum.ServiceType.GEO: [
            RegionSet,
            Region,
            RegionRelation,
            RegionSetShape,
        ],
        enum.ServiceType.SEQDB: [
            PhylogeneticTree,
        ],
        enum.ServiceType.CASE: [
            TreeAlgorithmClass,
            TreeAlgorithm,
            GeneticDistanceProtocol,
            RefDim,
            RefCol,
            CaseTypeSetCategory,
            CaseType,
            CaseTypeSet,
            CaseTypeSetMember,
            Dim,
            Col,
            ColSet,
            ColSetMember,
            CompleteCaseType,
            Case,
            CaseIdentifier,
            CaseSetCategory,
            CaseSetStatus,
            CaseSet,
            CaseSetMember,
            CaseDataCollectionLink,
            CaseSetDataCollectionLink,
            RefDataAccess,
            ReadSetForUpload,
            SeqForUpload,
            CaseForUpload,
            CaseBatchForUpload,
            CaseUploadResult,
            CaseBatchUploadResult,
            CaseStats,
            CaseQuery,
            CaseQueryResult,
            CaseSetQuery,
            CaseRights,
            CaseSetRights,
            CaseSeqDistance,
        ],
        enum.ServiceType.ABAC: list(
            _COMMON_SORTED_MODELS_BY_SERVICE_TYPE[common_enum.ServiceType.ABAC]
        )
        + [
            OrganizationAccessCasePolicy,
            OrganizationShareCasePolicy,
            UserAccessCasePolicy,
            UserShareCasePolicy,
        ],
    }
)

SORTED_SERVICE_TYPES = tuple(SORTED_MODELS_BY_SERVICE_TYPE.keys())

COMMON_MODEL_MAP: dict[type[fastapp.Model], type[fastapp.Model]] = {}

# Additional field properties for models that have already been stored (persisted)
STORED_MODEL_FIELD_PROPS: dict[type[fastapp.Model], dict[str, ModelFieldProps]] = {
    Case: {
        "omopdb_cohort_trace": ModelFieldProps(
            is_mutable_always=True,
            is_sub_field_dict=True,
        ),
        "seqdb_sample_trace": ModelFieldProps(
            is_mutable_always=True,
            is_sub_field_dict=True,
        ),
        "content": ModelFieldProps(is_mutable_always=True, is_sub_field_dict=True),
        "created_in_data_collection_id": ModelFieldProps(),
        "timed_at": ModelFieldProps(is_mutable_always=True),
    },
}
complete_stored_model_field_props(
    STORED_MODEL_FIELD_PROPS, SORTED_MODELS_BY_SERVICE_TYPE
)
add_parent_class_docs(
    set.union(
        *[
            set(y)  # type: ignore[arg-type]
            for x, y in SORTED_MODELS_BY_SERVICE_TYPE.items()
            if x
            not in {
                enum.ServiceType.AUTH,
                enum.ServiceType.SYSTEM,
                enum.ServiceType.RBAC,
                enum.ServiceType.ORGANIZATION,
            }
        ]
    ),
    exclude=(Model,),
)

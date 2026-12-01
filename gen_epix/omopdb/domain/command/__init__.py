"""Expose shared and OMOP command types plus command-registration metadata.

commondb commands cover users, organizations, authorization, and system
operations. OMOP commands cover model-specific CRUD operations, person upload,
and person or specimen retrieval. `COMMANDS_BY_SERVICE_TYPE` and
`COMMON_COMMAND_MAP` support domain composition and shared-command mapping.
"""

# pylint: disable=useless-import-alias
from gen_epix import fastapp
from gen_epix.commondb.domain import command as commondb_command
from gen_epix.commondb.domain import enum as common_enum
from gen_epix.commondb.domain.command import (
    COMMANDS_BY_SERVICE_TYPE as _COMMON_COMMANDS_BY_SERVICE_TYPE,
)
from gen_epix.commondb.domain.command import Command as Command
from gen_epix.commondb.domain.command import ContactCrudCommand as ContactCrudCommand
from gen_epix.commondb.domain.command import CrudCommand as CrudCommand
from gen_epix.commondb.domain.command import (
    DataCollectionCrudCommand as DataCollectionCrudCommand,
)
from gen_epix.commondb.domain.command import (
    DataCollectionSetCrudCommand as DataCollectionSetCrudCommand,
)
from gen_epix.commondb.domain.command import (
    DataCollectionSetDataCollectionUpdateAssociationCommand as DataCollectionSetDataCollectionUpdateAssociationCommand,
)
from gen_epix.commondb.domain.command import (
    DataCollectionSetMemberCrudCommand as DataCollectionSetMemberCrudCommand,
)
from gen_epix.commondb.domain.command import (
    GetIdentityProvidersCommand as GetIdentityProvidersCommand,
)
from gen_epix.commondb.domain.command import (
    IdentifierIssuerCrudCommand as IdentifierIssuerCrudCommand,
)
from gen_epix.commondb.domain.command import InviteUserCommand as InviteUserCommand
from gen_epix.commondb.domain.command import (
    OrganizationAdminPolicyCrudCommand as OrganizationAdminPolicyCrudCommand,
)
from gen_epix.commondb.domain.command import (
    OrganizationCrudCommand as OrganizationCrudCommand,
)
from gen_epix.commondb.domain.command import (
    OrganizationSetCrudCommand as OrganizationSetCrudCommand,
)
from gen_epix.commondb.domain.command import (
    OrganizationSetMemberCrudCommand as OrganizationSetMemberCrudCommand,
)
from gen_epix.commondb.domain.command import (
    OrganizationSetOrganizationUpdateAssociationCommand as OrganizationSetOrganizationUpdateAssociationCommand,
)
from gen_epix.commondb.domain.command import OutageCrudCommand as OutageCrudCommand
from gen_epix.commondb.domain.command import (
    RegisterInvitedUserCommand as RegisterInvitedUserCommand,
)
from gen_epix.commondb.domain.command import (
    RetrieveOrganizationAdminNameEmailsCommand as RetrieveOrganizationAdminNameEmailsCommand,
)
from gen_epix.commondb.domain.command import (
    RetrieveOrganizationContactsCommand as RetrieveOrganizationContactsCommand,
)
from gen_epix.commondb.domain.command import (
    RetrieveOutagesCommand as RetrieveOutagesCommand,
)
from gen_epix.commondb.domain.command import (
    RetrieveOwnPermissionsCommand as RetrieveOwnPermissionsCommand,
)
from gen_epix.commondb.domain.command import (
    RetrieveOwnUserCommand as RetrieveOwnUserCommand,
)
from gen_epix.commondb.domain.command import SiteCrudCommand as SiteCrudCommand
from gen_epix.commondb.domain.command import (
    UpdateAssociationCommand as UpdateAssociationCommand,
)
from gen_epix.commondb.domain.command import UpdateUserCommand as UpdateUserCommand
from gen_epix.commondb.domain.command import (
    UpdateUserOwnOrganizationCommand as UpdateUserOwnOrganizationCommand,
)
from gen_epix.commondb.domain.command import UserCrudCommand as UserCrudCommand
from gen_epix.commondb.domain.command import (
    UserInvitationCrudCommand as UserInvitationCrudCommand,
)
from gen_epix.commondb.domain.command.abac import (
    RetrieveOrganizationsUnderAdminCommand as RetrieveOrganizationsUnderAdminCommand,
)
from gen_epix.commondb.domain.command.organization import (
    RetrieveInviteUserConstraintsCommand as RetrieveInviteUserConstraintsCommand,
)
from gen_epix.commondb.domain.command.rbac import (
    RetrieveSubRolesCommand as RetrieveSubRolesCommand,
)
from gen_epix.omopdb.domain import enum
from gen_epix.omopdb.domain.command.omop import (
    AddCohortTracesCommand as AddCohortTracesCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    AddSpecimenTracesCommand as AddSpecimenTracesCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    CareSiteCrudCommand as CareSiteCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    CdmSourceCrudCommand as CdmSourceCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import CohortCrudCommand as CohortCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    CohortDefinitionCrudCommand as CohortDefinitionCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConceptAncestorCrudCommand as ConceptAncestorCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConceptClassCrudCommand as ConceptClassCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import ConceptCrudCommand as ConceptCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    ConceptRelationshipCrudCommand as ConceptRelationshipCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConceptSynonymCrudCommand as ConceptSynonymCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConditionEraCrudCommand as ConditionEraCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConditionOccurrenceCrudCommand as ConditionOccurrenceCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ConditionOccurrenceIdentifierCrudCommand as ConditionOccurrenceIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import CostCrudCommand as CostCrudCommand
from gen_epix.omopdb.domain.command.omop import DeathCrudCommand as DeathCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    DeathIdentifierCrudCommand as DeathIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    DeviceExposureCrudCommand as DeviceExposureCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    DeviceExposureIdentifierCrudCommand as DeviceExposureIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import DomainCrudCommand as DomainCrudCommand
from gen_epix.omopdb.domain.command.omop import DoseEraCrudCommand as DoseEraCrudCommand
from gen_epix.omopdb.domain.command.omop import DrugEraCrudCommand as DrugEraCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    DrugExposureCrudCommand as DrugExposureCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    DrugExposureIdentifierCrudCommand as DrugExposureIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    DrugStrengthCrudCommand as DrugStrengthCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import EpisodeCrudCommand as EpisodeCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    EpisodeEventCrudCommand as EpisodeEventCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    FactRelationshipCrudCommand as FactRelationshipCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    LocationCrudCommand as LocationCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    MeasurementCrudCommand as MeasurementCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    MeasurementIdentifierCrudCommand as MeasurementIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    MeasurementRelationCrudCommand as MeasurementRelationCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    MeasurementRelationIdentifierCrudCommand as MeasurementRelationIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    MetadataCrudCommand as MetadataCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import NoteCrudCommand as NoteCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    NoteIdentifierCrudCommand as NoteIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import NoteNlpCrudCommand as NoteNlpCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    NoteNlpIdentifierCrudCommand as NoteNlpIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ObservationCrudCommand as ObservationCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ObservationIdentifierCrudCommand as ObservationIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ObservationPeriodCrudCommand as ObservationPeriodCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ObservationPeriodIdentifierCrudCommand as ObservationPeriodIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    PayerPlanPeriodCrudCommand as PayerPlanPeriodCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import PersonCrudCommand as PersonCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    PersonIdentifierCrudCommand as PersonIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ProcedureOccurrenceCrudCommand as ProcedureOccurrenceCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ProcedureOccurrenceIdentifierCrudCommand as ProcedureOccurrenceIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    ProviderCrudCommand as ProviderCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    RelationshipCrudCommand as RelationshipCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    RetrieveCohortIdsBySpecimenIdsCommand as RetrieveCohortIdsBySpecimenIdsCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    RetrievePersonsByIdCommand as RetrievePersonsByIdCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    RetrievePersonsByQueryCommand as RetrievePersonsByQueryCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    RetrieveSpecimenIdsByCohortIdsCommand as RetrieveSpecimenIdsByCohortIdsCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    SourceToConceptMapCrudCommand as SourceToConceptMapCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    SpecimenCrudCommand as SpecimenCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    SpecimenIdentifierCrudCommand as SpecimenIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    UploadPersonsCommand as UploadPersonsCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    VisitDetailCrudCommand as VisitDetailCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    VisitDetailIdentifierCrudCommand as VisitDetailIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    VisitOccurrenceCrudCommand as VisitOccurrenceCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import (
    VisitOccurrenceIdentifierCrudCommand as VisitOccurrenceIdentifierCrudCommand,
)
from gen_epix.omopdb.domain.command.omop import VocabularyCrudCommand
from gen_epix.omopdb.domain.command.omop import (
    VocabularyCrudCommand as VocabularyCrudCommand,
)
from gen_epix.omopdb.domain.command.system import (
    DeleteAllOperationalDataCommand as DeleteAllOperationalDataCommand,
)
from gen_epix.omopdb.domain.command.system import (
    DeleteAllRefDataCommand as DeleteAllRefDataCommand,
)

COMMANDS_BY_SERVICE_TYPE: dict[enum.ServiceType, set[type[fastapp.Command]]] = {
    # Specific commands
    enum.ServiceType.ABAC: set(
        _COMMON_COMMANDS_BY_SERVICE_TYPE[common_enum.ServiceType.ABAC]
    )
    | set(),
    enum.ServiceType.OMOP: {
        CareSiteCrudCommand,
        CdmSourceCrudCommand,
        CohortCrudCommand,
        CohortDefinitionCrudCommand,
        ConceptAncestorCrudCommand,
        ConceptClassCrudCommand,
        ConceptCrudCommand,
        ConceptRelationshipCrudCommand,
        ConceptSynonymCrudCommand,
        ConditionEraCrudCommand,
        ConditionOccurrenceCrudCommand,
        ConditionOccurrenceIdentifierCrudCommand,
        CostCrudCommand,
        DeathCrudCommand,
        DeathIdentifierCrudCommand,
        DeviceExposureCrudCommand,
        DeviceExposureIdentifierCrudCommand,
        DomainCrudCommand,
        DoseEraCrudCommand,
        DrugEraCrudCommand,
        DrugExposureCrudCommand,
        DrugExposureIdentifierCrudCommand,
        DrugStrengthCrudCommand,
        EpisodeCrudCommand,
        EpisodeEventCrudCommand,
        FactRelationshipCrudCommand,
        LocationCrudCommand,
        MeasurementCrudCommand,
        MeasurementIdentifierCrudCommand,
        MeasurementRelationCrudCommand,
        MeasurementRelationIdentifierCrudCommand,
        MetadataCrudCommand,
        NoteCrudCommand,
        NoteIdentifierCrudCommand,
        NoteNlpCrudCommand,
        NoteNlpIdentifierCrudCommand,
        ObservationCrudCommand,
        ObservationIdentifierCrudCommand,
        ObservationPeriodCrudCommand,
        ObservationPeriodIdentifierCrudCommand,
        PayerPlanPeriodCrudCommand,
        PersonCrudCommand,
        PersonIdentifierCrudCommand,
        ProcedureOccurrenceCrudCommand,
        ProcedureOccurrenceIdentifierCrudCommand,
        ProviderCrudCommand,
        RelationshipCrudCommand,
        SourceToConceptMapCrudCommand,
        SpecimenCrudCommand,
        SpecimenIdentifierCrudCommand,
        UploadPersonsCommand,
        RetrievePersonsByIdCommand,
        RetrievePersonsByQueryCommand,
        RetrieveSpecimenIdsByCohortIdsCommand,
        RetrieveCohortIdsBySpecimenIdsCommand,
        AddCohortTracesCommand,
        AddSpecimenTracesCommand,
        VisitDetailCrudCommand,
        VisitDetailIdentifierCrudCommand,
        VisitOccurrenceCrudCommand,
        VisitOccurrenceIdentifierCrudCommand,
        VocabularyCrudCommand,
    },
    # Common commands
    enum.ServiceType.AUTH: set(
        _COMMON_COMMANDS_BY_SERVICE_TYPE[common_enum.ServiceType.AUTH]
    ),
    enum.ServiceType.SYSTEM: set(
        _COMMON_COMMANDS_BY_SERVICE_TYPE[common_enum.ServiceType.SYSTEM]
    )
    - {
        commondb_command.DeleteAllOperationalDataCommand,
        commondb_command.DeleteAllRefDataCommand,
    }
    | {DeleteAllOperationalDataCommand, DeleteAllRefDataCommand},
    enum.ServiceType.RBAC: set(
        _COMMON_COMMANDS_BY_SERVICE_TYPE[common_enum.ServiceType.RBAC]
    ),
    enum.ServiceType.ORGANIZATION: set(
        _COMMON_COMMANDS_BY_SERVICE_TYPE[common_enum.ServiceType.ORGANIZATION]
    ),
}

COMMON_COMMAND_MAP: dict[type[fastapp.Command], type[fastapp.Command]] = {
    commondb_command.UserCrudCommand: UserCrudCommand,
    commondb_command.UserInvitationCrudCommand: UserInvitationCrudCommand,
    commondb_command.InviteUserCommand: InviteUserCommand,
    commondb_command.UpdateUserCommand: UpdateUserCommand,
    commondb_command.OrganizationAdminPolicyCrudCommand: OrganizationAdminPolicyCrudCommand,
    commondb_command.DeleteAllOperationalDataCommand: DeleteAllOperationalDataCommand,
    commondb_command.DeleteAllRefDataCommand: DeleteAllRefDataCommand,
}

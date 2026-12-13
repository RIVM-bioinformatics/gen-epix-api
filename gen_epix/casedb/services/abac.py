"""Resolve casedb attribute-based case and reference-data authorization."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, ClassVar
from uuid import UUID

from cachetools import TTLCache, cached

from gen_epix.casedb import policies as policies
from gen_epix.casedb.domain import command, enum, exc, model
from gen_epix.casedb.domain.service.abac import BaseAbacService
from gen_epix.commondb.domain import enum as commondb_enum
from gen_epix.commondb.domain.enum import RoleSet as CommonRoleSet
from gen_epix.fastapp import CrudOperation, EventTiming
from gen_epix.fastapp.model import Command
from gen_epix.filter import (
    CompositeFilter,
    EqualsBooleanFilter,
    EqualsUuidFilter,
    LogicalOperator,
    UuidSetFilter,
)
from gen_epix.util import map_paired_elements

# This service keeps the related case and reference-data authorization flows together.
# pylint: disable=too-many-lines


class AbacService(BaseAbacService):
    """Encapsulates casedb ABAC policy registration and effective-rights lookup.

    Case authorization intersects active organization and user policies by case
    type and data collection. Reference-data authorization derives the metadata
    visible through active organization policies. Cached results are invalidated
    after commands that can change those effective rights.
    """

    CACHE_INVALIDATION_COMMANDS: ClassVar[tuple[type[Command], ...]] = (
        command.UserAccessCasePolicyCrudCommand,
        command.UserShareCasePolicyCrudCommand,
        command.OrganizationAccessCasePolicyCrudCommand,
        command.OrganizationShareCasePolicyCrudCommand,
        command.UpdateUserOwnOrganizationCommand,
    )
    _GET_CASE_ABAC_CACHE: ClassVar[TTLCache] = TTLCache(maxsize=1024, ttl=300)
    _GET_REF_DATA_ACCESS_CACHE: ClassVar[TTLCache] = TTLCache(maxsize=1024, ttl=300)

    def _invalidate_cache(self, _cmd: Command) -> None:
        """Clear inherited user caches and casedb effective-rights caches.

        Args:
            _cmd: Completed command that triggered cache invalidation.
        """
        super()._invalidate_cache(_cmd)
        self._get_case_abac_cached.cache_clear()
        self._get_ref_data_access_cached.cache_clear()

    def register_policies(
        self,
        organization_admin_write_commands: set[type[Command]] | None = None,
        read_user_commands: set[type[Command]] | None = None,
        update_user_commands: set[type[Command]] | None = None,
        read_organization_results_only_commands: set[type[Command]] | None = None,
        read_self_results_only_commands: set[type[Command]] | None = None,
        **kwargs: Any,
    ) -> None:
        """Register common ABAC policies and DURING-phase case authorization.

        Args:
            organization_admin_write_commands: Commands restricted to organization
                administrators for writes.
            read_user_commands: Commands allowed to read user information.
            update_user_commands: Commands allowed to update user information.
            read_organization_results_only_commands: Read commands whose results are
                restricted to the user's organization scope.
            read_self_results_only_commands: Read commands restricted to the user.
        """
        super().register_policies(
            organization_admin_write_commands=organization_admin_write_commands,
            read_user_commands=read_user_commands,
            update_user_commands=update_user_commands,
            read_organization_results_only_commands=read_organization_results_only_commands,
            read_self_results_only_commands=read_self_results_only_commands,
        )
        policy = policies.CaseAbacPolicy(self)
        f = self.app.register_policy
        for command_class in BaseAbacService.CASE_ABAC_COMMANDS:
            f(command_class, policy, EventTiming.DURING)

    def get_case_abac(self, cmd: command.Command) -> model.CaseAbac:
        """Return effective case rights for the command's authenticated user.

        Args:
            cmd: Command whose user determines the effective case rights.

        Returns:
            Cached intersection of organization and user case policies.

        Raises:
            UnauthorizedAuthError: If the command has no persisted user.
        """
        if cmd.user is None or cmd.user.id is None:
            raise exc.UnauthorizedAuthError("94c7218c", "Command has no user")
        user_id: UUID = cmd.user.id  # type: ignore[assignment]
        return self._get_case_abac_cached(user_id)

    def retrieve_ref_data_access(
        self, cmd: command.RetrieveRefDataAccessCommand
    ) -> model.RefDataAccess:
        """Return the reference-data access for a user.

        Unauthenticated internal commands receive unrestricted access. Authenticated
        users receive their cached role- and organization-derived scope.

        Args:
            cmd: RetrieveRefDataAccessCommand whose user determines reference-data visibility.

        Returns:
            Effective reference-data access for the command.
        """
        user = cmd.user
        if user is None:
            return model.RefDataAccess(
                user_id=None,
                is_full_access=True,
                case_type_set_ids=set(),
                case_type_ids=set(),
                col_set_ids=set(),
                col_ids=set(),
                dim_ids=set(),
                ref_dim_ids=set(),
                ref_col_ids=set(),
            )
        return self._get_ref_data_access_cached(user)  # type: ignore

    def update_user_own_organization(
        self,
        cmd: command.UpdateUserOwnOrganizationCommand,
    ) -> model.User:
        """Move a user to an organization and replace their case policies.

        Behaviour:
        - Update User.organization
        - Create UserAccessCasePolicies for the user and their new organization, that
          are the union of all UserAccessCasePolicies for that organization. Analogous
          for UserShareCasePolicies.

        - Delete any OrganizationAdminPolicy for the user and their previous
          organization
        - Delete any UserAccessCasePolicy for the user and their previous organization.
          Analogous for UserShareCasePolicy.
        - Create UserAccessCasePolicies for the user and their new organization, one
          for each OrganizationAccessCasePolicy for the new organization combined with
          each CaseTypeSet and rights from the user's UserAccessCasePolicies from
          the previous organization. Analogous for OrganizationShareCasePolicy and
          UserShareCasePolicy.

        Args:
            cmd: Organization update command carrying the target organization.

        Returns:
            The updated user, or the original user when no change is required.

        Raises:
            FeatureDisabledServiceError: If own-organization updates are disabled.
        """
        if not self.app.get_feature_flag(
            commondb_enum.FeatureFlag.UPDATE_OWN_ORGANIZATION
        ):
            raise exc.FeatureDisabledServiceError(
                "4978f1f8", "Updating own organization is disabled"
            )

        is_new_user = cmd.is_new_user
        tgt_organization_id = cmd.organization_id
        assert cmd.user is not None
        user: model.User = cmd.user  # type: ignore[assignment]
        assert user.id is not None

        # Special case: new organization is same as current
        if user.organization_id == tgt_organization_id and not is_new_user:
            return user

        with self.repository.uow():
            # Get all current user access and share case policies
            user_access_case_policies: list[model.UserAccessCasePolicy] = (
                self.app.handle(
                    command.UserAccessCasePolicyCrudCommand(
                        user=user,
                        obj_ids=None,
                        operation=CrudOperation.READ_ALL,
                        query_filter=EqualsUuidFilter(
                            key="user_id",
                            value=user.id,
                        ),
                    )
                )
            )
            user_share_case_policies: list[model.UserShareCasePolicy] = self.app.handle(
                command.UserShareCasePolicyCrudCommand(
                    user=user,
                    obj_ids=None,
                    operation=CrudOperation.READ_ALL,
                    query_filter=EqualsUuidFilter(
                        key="user_id",
                        value=user.id,
                    ),
                )
            )
            # Get all target organization access and share case policies
            organization_access_case_policies: list[
                model.OrganizationAccessCasePolicy
            ] = self.app.handle(
                command.OrganizationAccessCasePolicyCrudCommand(
                    user=user,
                    obj_ids=None,
                    operation=CrudOperation.READ_ALL,
                    query_filter=EqualsUuidFilter(
                        key="organization_id",
                        value=tgt_organization_id,
                    ),
                )
            )
            organization_share_case_policies: list[
                model.OrganizationShareCasePolicy
            ] = self.app.handle(
                command.OrganizationShareCasePolicyCrudCommand(
                    user=user,
                    obj_ids=None,
                    operation=CrudOperation.READ_ALL,
                    query_filter=EqualsUuidFilter(
                        key="organization_id",
                        value=tgt_organization_id,
                    ),
                )
            )
            # Convert target organization policies to new user policies
            new_user_access_case_policies = [
                model.UserAccessCasePolicy(
                    user_id=user.id, **x.model_dump(exclude={"id"})
                )
                for x in organization_access_case_policies
            ]
            new_user_share_case_policies = [
                model.UserShareCasePolicy(
                    user_id=user.id, **x.model_dump(exclude={"id"})
                )
                for x in organization_share_case_policies
            ]
            # Delete the current user policies
            if user_access_case_policies:
                _ = self.app.handle(
                    command.UserAccessCasePolicyCrudCommand(
                        user=user,
                        obj_ids=[
                            x.id
                            for x in user_access_case_policies  # type: ignore[misc]
                        ],
                        operation=CrudOperation.DELETE_SOME,
                    )
                )
            if user_share_case_policies:
                _ = self.app.handle(
                    command.UserShareCasePolicyCrudCommand(
                        user=user,
                        obj_ids=[
                            x.id
                            for x in user_share_case_policies  # type: ignore[misc]
                        ],
                        operation=CrudOperation.DELETE_SOME,
                    )
                )
            # Store the new user policies
            new_user_access_case_policies = self.app.handle(
                command.UserAccessCasePolicyCrudCommand(
                    user=user,
                    objs=new_user_access_case_policies,  # type: ignore[arg-type]
                    operation=CrudOperation.CREATE_SOME,
                )
            )
            new_user_share_case_policies = self.app.handle(
                command.UserShareCasePolicyCrudCommand(
                    user=user,
                    objs=new_user_share_case_policies,  # type: ignore[arg-type]
                    operation=CrudOperation.CREATE_SOME,
                )
            )
            # Change the user organization
            updated_user = user.model_copy()
            updated_user.organization_id = tgt_organization_id
            user = self.app.handle(
                command.UserCrudCommand(
                    user=user,
                    objs=updated_user,
                    operation=CrudOperation.UPDATE_ONE,
                )
            )

        return user

    @cached(cache=_GET_CASE_ABAC_CACHE, key=lambda self, user_id: user_id)  # type: ignore[misc]
    # Resolving the complete case-policy intersection requires these local maps.
    # pylint: disable=too-many-locals
    def _get_case_abac_cached(
        self,
        user_id: UUID,
    ) -> model.CaseAbac:
        """Compute effective case rights for a persisted user.

        Application administrators receive full access. Other users receive only
        rights present in both their active user policies and their organization's
        active policies, with column rights limited to the case type's columns.

        Args:
            user_id: Identifier of the user whose rights are resolved.

        Returns:
            Effective case access and sharing rights grouped by case type and data
            collection.
        """
        user = self._get_user_by_id_cached(user_id)  # type: ignore
        organization_id = user.organization_id
        # @ABAC: Special case: user has full access, defined as all active private data collection policies and all active organization access and share case policies
        is_full_access = not self.role_set_map[CommonRoleSet.GE_APP_ADMIN].isdisjoint(
            user.roles
        )
        if is_full_access:
            return model.CaseAbac(
                is_full_access=True,
                case_type_access_abacs={},
                case_type_share_abacs={},
            )
        # Get filters for all the policies
        organization_filter = CompositeFilter(
            filters=[  # type: ignore[arg-type]
                EqualsBooleanFilter(key="is_active", value=True),
                EqualsUuidFilter(key="organization_id", value=organization_id),
            ],
            operator=LogicalOperator.AND,
        )
        user_filter = CompositeFilter(
            filters=[  # type: ignore[arg-type]
                EqualsBooleanFilter(key="is_active", value=True),
                EqualsUuidFilter(key="user_id", value=user_id),
            ],
            operator=LogicalOperator.AND,
        )

        # Retrieve all the policies as well as the CaseTypeSetMembers and ColSetMembers
        with self.repository.uow() as uow:
            # Retrieve organization access and share case policies
            organization_access_case_policies: list[
                model.OrganizationAccessCasePolicy
            ] = self.repository.crud(
                uow,
                user_id=user_id,
                model_class=model.OrganizationAccessCasePolicy,
                operation=CrudOperation.READ_ALL,
                filter=organization_filter,
            )
            organization_share_case_policies: list[
                model.OrganizationShareCasePolicy
            ] = self.repository.crud(
                uow,
                user_id=user_id,
                model_class=model.OrganizationShareCasePolicy,
                operation=CrudOperation.READ_ALL,
                filter=organization_filter,
            )
            # Retrieve user access and share case policies
            user_access_case_policies: list[model.UserAccessCasePolicy] = (
                self.repository.crud(
                    uow,
                    user_id=user_id,
                    model_class=model.UserAccessCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=user_filter,
                )
            )
            user_share_case_policies: list[model.UserShareCasePolicy] = (
                self.repository.crud(
                    uow,
                    user_id=user_id,
                    model_class=model.UserShareCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=user_filter,
                )
            )
            # Retrieve Cols per CaseType
            col_map: dict[UUID, set[UUID]] = map_paired_elements(  # type: ignore[assignment]
                [
                    (x.case_type_id, x.id)
                    for x in self.app.handle(
                        command.ColCrudCommand(
                            user=user,
                            objs=None,
                            obj_ids=None,
                            operation=CrudOperation.READ_ALL,
                        ),
                    )
                ],
                as_set=True,
            )
            # Retrieve relevant CaseTypeSetMembers and ColSetMembers
            all_case_policies: list[
                model.OrganizationAccessCasePolicy
                | model.UserAccessCasePolicy
                | model.OrganizationShareCasePolicy
                | model.UserShareCasePolicy
            ] = (
                organization_access_case_policies
                + organization_share_case_policies
                + user_access_case_policies
                + user_share_case_policies
            )
            case_type_set_ids = frozenset(x.case_type_set_id for x in all_case_policies)
            case_type_set_member_map: dict[UUID, set[UUID]] = map_paired_elements(  # type: ignore[assignment]
                [
                    (x.case_type_set_id, x.case_type_id)
                    for x in self.app.handle(
                        command.CaseTypeSetMemberCrudCommand(
                            user=user,
                            objs=None,
                            obj_ids=None,
                            operation=CrudOperation.READ_ALL,
                            query_filter=UuidSetFilter(
                                key="case_type_set_id",
                                members=frozenset(case_type_set_ids),
                            ),
                        ),
                    )
                ],
                as_set=True,
            )
            all_access_case_policies: list[
                model.OrganizationAccessCasePolicy | model.UserAccessCasePolicy
            ] = organization_access_case_policies + user_access_case_policies
            col_set_ids: set[UUID] = {
                x.read_col_set_id for x in all_access_case_policies if x.read_col_set_id
            } | {
                x.write_col_set_id
                for x in all_access_case_policies
                if x.write_col_set_id
            }
            col_set_member_map: dict[UUID, set[UUID]] = map_paired_elements(  # type: ignore[assignment]
                [
                    (x.col_set_id, x.col_id)
                    for x in self.app.handle(
                        command.ColSetMemberCrudCommand(
                            user=user,
                            objs=None,
                            obj_ids=None,
                            operation=CrudOperation.READ_ALL,
                            query_filter=UuidSetFilter(
                                key="col_set_id",
                                members=frozenset(col_set_ids),
                            ),
                        ),
                    )
                ],
                as_set=True,
            )

        # Create and return the case abac object with the intersection of the rights
        return model.CaseAbac(
            is_full_access=is_full_access,
            case_type_access_abacs=AbacService._get_access_intersect(
                organization_access_case_policies,
                user_access_case_policies,
                case_type_set_member_map,
                col_map,
                col_set_member_map,
            ),
            case_type_share_abacs=AbacService._get_share_intersect(
                organization_share_case_policies,
                user_share_case_policies,
                case_type_set_member_map,
            ),
        )

    @cached(cache=_GET_REF_DATA_ACCESS_CACHE, key=lambda self, user: user.id)
    # Reference-data scope composes several policy and membership maps.
    # pylint: disable=too-many-locals
    def _get_ref_data_access_cached(self, user: model.User) -> model.RefDataAccess:
        """Compute reference-data access from roles and organization policies.

        Reference-data administrators receive full access. Organization
        administrators include every organization covered by an active admin policy;
        other users receive the intersection of their active policies and their
        organization's policies. Visible case types, columns, and dimensions are
        derived from the resulting scope.

        Args:
            user: Persisted user whose scope is resolved.

        Returns:
            Effective reference-data access identifiers for the user.
        """
        assert user.id is not None
        if not self.role_set_map[CommonRoleSet.GE_REFDATA_ADMIN].isdisjoint(user.roles):
            # REFDATA_ADMIN or above has full access, return unrestricted
            # (the is_full_access check in individual handlers will handle this)
            return model.RefDataAccess(
                user_id=user.id,
                is_full_access=True,
                case_type_set_ids=set(),
                case_type_ids=set(),
                col_set_ids=set(),
                col_ids=set(),
                dim_ids=set(),
                ref_dim_ids=set(),
                ref_col_ids=set(),
            )

        is_org_admin = not self.role_set_map[CommonRoleSet.GE_ORG_ADMIN].isdisjoint(
            user.roles
        )
        with self.repository.uow() as uow:
            # Determine applicable organisation(s)
            organization_ids: set[UUID] = {user.organization_id}
            if is_org_admin:
                # ORG_ADMIN (rest of roles handled earlier): add all organizations that this user is admin for
                organization_admin_policies: list[model.OrganizationAdminPolicy] = (
                    self.repository.crud(
                        uow,
                        user.id,
                        self.organization_admin_policy_model_class,
                        CrudOperation.READ_ALL,
                        filter=CompositeFilter(
                            operator=LogicalOperator.AND,
                            filters=[  # type: ignore[arg-type]
                                EqualsUuidFilter(key="user_id", value=user.id),  # type: ignore[arg-type]
                                EqualsBooleanFilter(key="is_active", value=True),
                            ],
                        ),
                    )
                )
                organization_ids |= {
                    x.organization_id for x in organization_admin_policies
                }

            # Retrieve active organization policies for the applicable organizations.
            organization_ids_fs: frozenset[UUID] = frozenset(organization_ids)
            org_filter = CompositeFilter(
                filters=[
                    EqualsBooleanFilter(key="is_active", value=True),
                    UuidSetFilter(key="organization_id", members=organization_ids_fs),
                ],
                operator=LogicalOperator.AND,
            )

            # Retrieve organization access and share case policies
            org_access_policies: list[model.OrganizationAccessCasePolicy] = (
                self.repository.crud(
                    uow,
                    user_id=None,
                    model_class=model.OrganizationAccessCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=org_filter,
                )
            )
            org_share_policies: list[model.OrganizationShareCasePolicy] = (
                self.repository.crud(
                    uow,
                    user_id=None,
                    model_class=model.OrganizationShareCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=org_filter,
                )
            )

            # Organization administrators use organization scope alone. Other
            # users are constrained by their own active access and share policies.
            user_access_policies: list[model.UserAccessCasePolicy] = []
            user_share_policies: list[model.UserShareCasePolicy] = []
            if not is_org_admin:
                user_filter = CompositeFilter(
                    filters=[
                        EqualsBooleanFilter(key="is_active", value=True),
                        EqualsUuidFilter(key="user_id", value=user.id),
                    ],
                    operator=LogicalOperator.AND,
                )
                user_access_policies = self.repository.crud(
                    uow,
                    user_id=user.id,
                    model_class=model.UserAccessCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=user_filter,
                )
                user_share_policies = self.repository.crud(
                    uow,
                    user_id=user.id,
                    model_class=model.UserShareCasePolicy,
                    operation=CrudOperation.READ_ALL,
                    filter=user_filter,
                )

        # Determine policy scopes and load their CaseTypeSet memberships.
        case_policies: list[
            model.OrganizationAccessCasePolicy
            | model.OrganizationShareCasePolicy
            | model.UserAccessCasePolicy
            | model.UserShareCasePolicy
        ] = (
            org_access_policies
            + org_share_policies
            + user_access_policies
            + user_share_policies
        )
        policy_case_type_set_ids = {policy.case_type_set_id for policy in case_policies}
        policy_col_set_ids = {
            col_set_id
            for policy in org_access_policies + user_access_policies
            for col_set_id in (policy.read_col_set_id, policy.write_col_set_id)
            if col_set_id is not None
        }
        case_type_set_members: list[model.CaseTypeSetMember] = self.app.handle(
            command.CaseTypeSetMemberCrudCommand(
                user=user,
                objs=None,
                obj_ids=None,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="case_type_set_id",
                    members=frozenset(policy_case_type_set_ids),
                ),
            )
        )
        case_type_set_member_map: dict[UUID, set[UUID]] = map_paired_elements(  # type:ignore[assignment]
            [
                (member.case_type_set_id, member.case_type_id)
                for member in case_type_set_members
            ],
            as_set=True,
        )
        candidate_case_type_ids = set().union(*case_type_set_member_map.values())

        # Load the columns and policy-set memberships needed to intersect access.
        candidate_cols: list[model.Col] = self.app.handle(
            command.ColCrudCommand(
                user=None,  # User None to avoid ABAC checks, which otherwise would lead to a recursive call
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="case_type_id",
                    members=frozenset(candidate_case_type_ids),
                ),
            )
        )
        candidate_col_ids = {col.id for col in candidate_cols if col.id is not None}

        # Include policy-set memberships for access calculation and all candidate
        # columns so the final ColSet scope can be derived from accessible columns.
        col_set_members: list[model.ColSetMember] = self.app.handle(
            command.ColSetMemberCrudCommand(
                user=user,
                objs=None,
                obj_ids=None,
                operation=CrudOperation.READ_ALL,
                query_filter=CompositeFilter(
                    filters=[
                        UuidSetFilter(
                            key="col_set_id",
                            members=frozenset(policy_col_set_ids),
                        ),
                        UuidSetFilter(
                            key="col_id",
                            members=frozenset(candidate_col_ids),
                        ),
                    ],
                    operator=LogicalOperator.OR,
                ),
            )
        )

        if is_org_admin:
            case_type_ids = candidate_case_type_ids
            col_ids = {
                x.col_id
                for x in col_set_members
                if x.col_set_id in policy_col_set_ids and x.col_id in candidate_col_ids
            }
        else:
            col_set_member_map: dict[UUID, set[UUID]] = map_paired_elements(  # type:ignore[assignment]
                [(member.col_set_id, member.col_id) for member in col_set_members],
                as_set=True,
            )
            case_abac = model.CaseAbac(
                is_full_access=False,
                case_type_access_abacs=self._get_access_intersect(
                    org_access_policies,
                    user_access_policies,
                    case_type_set_member_map,
                    map_paired_elements(  # type:ignore[arg-type]
                        [
                            (x.case_type_id, x.id)
                            for x in candidate_cols
                            if x.id is not None
                        ],
                        as_set=True,
                    ),
                    col_set_member_map,
                ),
                case_type_share_abacs=self._get_share_intersect(
                    org_share_policies,
                    user_share_policies,
                    case_type_set_member_map,
                ),
            )
            case_type_ids = self._get_policy_pair_case_type_ids(
                org_access_policies,
                user_access_policies,
                case_type_set_member_map,
            ) | self._get_policy_pair_case_type_ids(
                org_share_policies,
                user_share_policies,
                case_type_set_member_map,
            )
            col_ids = case_abac.get_cols_with_any_rights()

        # Derive sets from final visibility rather than policy references.
        visible_case_type_set_members: list[model.CaseTypeSetMember] = self.app.handle(
            command.CaseTypeSetMemberCrudCommand(
                user=user,
                objs=None,
                obj_ids=None,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="case_type_id",
                    members=frozenset(case_type_ids),
                ),
            )
        )
        case_type_set_ids = {x.case_type_set_id for x in visible_case_type_set_members}
        col_set_ids = {x.col_set_id for x in col_set_members if x.col_id in col_ids}

        # Resolve metadata only for the final accessible columns.
        cols = [col for col in candidate_cols if col.id in col_ids]
        dim_ids = {x.dim_id for x in cols}
        ref_col_ids = {x.ref_col_id for x in cols}

        # Cols have already constrained these IDs to the user's allowed scope.
        case_repository = self.app.impl.repositories[enum.ServiceType.CASE]
        with case_repository.uow() as case_uow:
            ref_dim_ids: set[UUID] = {
                x
                for (x,) in case_repository.read_fields(
                    case_uow,
                    user.id,
                    model.RefCol,
                    ["ref_dim_id"],
                    filter=UuidSetFilter(key="id", members=frozenset(ref_col_ids)),
                )
            }

        return model.RefDataAccess(
            user_id=user.id,
            is_full_access=False,
            case_type_set_ids=case_type_set_ids,
            case_type_ids=case_type_ids,
            col_set_ids=col_set_ids,
            col_ids=col_ids,
            dim_ids=dim_ids,
            ref_dim_ids=ref_dim_ids,
            ref_col_ids=ref_col_ids,
        )

    @staticmethod
    def _get_policy_pair_case_type_ids(
        organization_policies: Sequence[
            model.OrganizationAccessCasePolicy | model.OrganizationShareCasePolicy
        ],
        user_policies: Sequence[model.UserAccessCasePolicy | model.UserShareCasePolicy],
        case_type_set_member_map: dict[UUID, set[UUID]],
    ) -> set[UUID]:
        """Return the union of CaseTypeSet-member intersections per collection pair.

        A policy pair is matched by ``data_collection_id``; its CaseTypeSet IDs may
        differ. Share source collections do not affect reference-data visibility.
        """
        case_type_ids: set[UUID] = set()
        for organization_policy in organization_policies:
            organization_case_type_ids = case_type_set_member_map.get(
                organization_policy.case_type_set_id, set()
            )
            for user_policy in user_policies:
                if (
                    organization_policy.data_collection_id
                    != user_policy.data_collection_id
                ):
                    continue
                user_case_type_ids = case_type_set_member_map.get(
                    user_policy.case_type_set_id, set()
                )
                case_type_ids.update(organization_case_type_ids & user_case_type_ids)
        return case_type_ids

    @staticmethod
    def _get_access_dict(
        case_policies: list[
            model.OrganizationAccessCasePolicy | model.UserAccessCasePolicy
        ],
        case_type_set_member_map: dict[UUID, set[UUID]],
        col_map: dict[UUID, set[UUID]],
        col_set_member_map: dict[UUID, set[UUID]],
    ) -> dict[UUID, dict[UUID, model.CaseTypeAccessAbac]]:
        """Expand access policies into rights by case type and data collection.

        Args:
            case_policies: Organization or user access policies to expand.
            case_type_set_member_map: Case types belonging to each case type set.
            col_map: Columns belonging to each case type.
            col_set_member_map: Columns belonging to each column set.

        Returns:
            Expanded access rights keyed by case type and data collection.
        """

        def _get_col_ids(
            col_set_id: UUID | None,
        ) -> set[UUID]:
            """Return column IDs in a configured set, or an empty set."""
            return col_set_member_map.get(col_set_id, set()) if col_set_id else set()

        dict_: dict[UUID, dict[UUID, model.CaseTypeAccessAbac]] = {}
        for x in case_policies:
            case_type_ids = case_type_set_member_map.get(x.case_type_set_id, set())
            is_private = (
                getattr(x, "is_private", True) if hasattr(x, "is_private") else True
            )
            # Create CaseTypeAccessAbac object for each CaseType id
            for case_type_id in case_type_ids:
                if case_type_id not in dict_:
                    dict_[case_type_id] = {}
                all_col_ids = col_map.get(case_type_id, set())
                case_type_access_abac = model.CaseTypeAccessAbac(
                    case_type_id=case_type_id,
                    data_collection_id=x.data_collection_id,
                    is_private=is_private,
                    add_case=x.add_case,
                    remove_case=x.remove_case,
                    read_col_ids=all_col_ids & _get_col_ids(x.read_col_set_id),
                    write_col_ids=all_col_ids & _get_col_ids(x.write_col_set_id),
                    add_case_set=x.add_case_set,
                    remove_case_set=x.remove_case_set,
                    read_case_set=x.read_case_set,
                    write_case_set=x.write_case_set,
                )
                dict_[case_type_id][x.data_collection_id] = case_type_access_abac
        return dict_

    @staticmethod
    def _get_access_intersect(
        organization_access_case_policies: list[model.OrganizationAccessCasePolicy],
        user_access_case_policies: list[model.UserAccessCasePolicy],
        case_type_set_member_map: dict[UUID, set[UUID]],
        col_map: dict[UUID, set[UUID]],
        col_set_member_map: dict[UUID, set[UUID]],
    ) -> dict[UUID, dict[UUID, model.CaseTypeAccessAbac]]:
        """Intersect organization and user case-access rights.

        Args:
            organization_access_case_policies: Organization-level access limits.
            user_access_case_policies: User-level access limits.
            case_type_set_member_map: Case types belonging to each case type set.
            col_map: Columns belonging to each case type.
            col_set_member_map: Columns belonging to each column set.

        Returns:
            Nonempty rights shared by both policy levels.
        """
        dict1: dict[UUID, dict[UUID, model.CaseTypeAccessAbac]] = (
            AbacService._get_access_dict(
                organization_access_case_policies,  # type: ignore[arg-type]
                case_type_set_member_map,
                col_map,
                col_set_member_map,
            )
        )
        dict2: dict[UUID, dict[UUID, model.CaseTypeAccessAbac]] = (
            AbacService._get_access_dict(
                user_access_case_policies,  # type: ignore[arg-type]
                case_type_set_member_map,
                col_map,
                col_set_member_map,
            )
        )
        dict3: dict[UUID, dict[UUID, model.CaseTypeAccessAbac]] = {}

        for case_type_id in set(dict1.keys()) & set(dict2.keys()):
            dict3[case_type_id] = {}
            data1 = dict1[case_type_id]
            data2 = dict2[case_type_id]
            for data_collection_id in set(data1.keys()) & set(data2.keys()):
                # Get both access case policies
                x = data1[data_collection_id]
                y = data2[data_collection_id]
                # Create the CaseType access abac object with the intersection of
                # the rights
                case_type_access_abac = model.CaseTypeAccessAbac(
                    case_type_id=case_type_id,
                    data_collection_id=data_collection_id,
                    is_private=x.is_private and y.is_private,
                    add_case=x.add_case and y.add_case,
                    remove_case=x.remove_case and y.remove_case,
                    read_col_ids=x.read_col_ids & y.read_col_ids,
                    write_col_ids=x.write_col_ids & y.write_col_ids,
                    add_case_set=x.add_case_set and y.add_case_set,
                    remove_case_set=x.remove_case_set and y.remove_case_set,
                    read_case_set=x.read_case_set and y.read_case_set,
                    write_case_set=x.write_case_set and y.write_case_set,
                )
                # Add to dict only if any rights remain
                if not case_type_access_abac.has_any_rights():
                    continue
                dict3[case_type_id][data_collection_id] = case_type_access_abac
        return dict3

    @staticmethod
    def _get_share_dict(
        case_policies: list[
            model.OrganizationShareCasePolicy | model.UserShareCasePolicy
        ],
        case_type_set_member_map: dict[UUID, set[UUID]],
    ) -> dict[UUID, dict[UUID, model.CaseTypeShareAbac]]:
        """Expand sharing policies into rights by case type and destination.

        Args:
            case_policies: Organization or user sharing policies to expand.
            case_type_set_member_map: Case types belonging to each case type set.

        Returns:
            Sharing rights keyed by case type and destination data collection.
        """
        dict_: dict[UUID, dict[UUID, model.CaseTypeShareAbac]] = {}
        for policy in case_policies:
            # Create CaseType share abac object for each CaseType id
            case_type_ids = case_type_set_member_map.get(policy.case_type_set_id, set())
            for case_type_id in case_type_ids:
                if case_type_id not in dict_:
                    dict_[case_type_id] = {}
                if policy.data_collection_id not in dict_[case_type_id]:
                    dict_[case_type_id][policy.data_collection_id] = (
                        model.CaseTypeShareAbac(
                            case_type_id=case_type_id,
                            data_collection_id=policy.data_collection_id,
                            add_case_from_data_collection_ids=set(),
                            remove_case_from_data_collection_ids=set(),
                            add_case_set_from_data_collection_ids=set(),
                            remove_case_set_from_data_collection_ids=set(),
                        )
                    )
                # Based on the policy, get the CaseTypeShareAbac object
                case_type_share_abac = dict_[case_type_id][policy.data_collection_id]
                case_type_share_abac = AbacService.get_case_type_share_abac_dict(
                    policy,
                    policy.data_collection_id,
                    policy.from_data_collection_id,
                    case_type_id,
                    case_type_share_abac,
                )
        return dict_

    @staticmethod
    # Retain this helper's established call signature for callers outside this module.
    # pylint: disable=unused-argument
    def get_case_type_share_abac_dict(
        policy: model.OrganizationShareCasePolicy | model.UserShareCasePolicy,
        data_collection_id: UUID,
        from_data_collection_id: UUID,
        case_type_id: UUID,
        case_type_share_abac: model.CaseTypeShareAbac,
    ) -> model.CaseTypeShareAbac:
        """Apply one policy's enabled sharing rights to an aggregate.

        Args:
            policy: Sharing policy whose enabled rights are applied.
            data_collection_id: Destination data collection for the aggregate.
            from_data_collection_id: Source data collection granted by the policy.
            case_type_id: Case type represented by the aggregate.
            case_type_share_abac: Mutable aggregate to update.

        Returns:
            The same aggregate after applying the policy rights.
        """
        if policy.add_case:
            case_type_share_abac.add_case_from_data_collection_ids.add(
                from_data_collection_id
            )
        if policy.remove_case:
            case_type_share_abac.remove_case_from_data_collection_ids.add(
                from_data_collection_id
            )
        if policy.add_case_set:
            case_type_share_abac.add_case_set_from_data_collection_ids.add(
                from_data_collection_id
            )
        if policy.remove_case_set:
            case_type_share_abac.remove_case_set_from_data_collection_ids.add(
                from_data_collection_id
            )

        return case_type_share_abac

    @staticmethod
    def _get_share_intersect(
        organization_share_case_policies: list[model.OrganizationShareCasePolicy],
        user_share_case_policies: list[model.UserShareCasePolicy],
        case_type_set_member_map: dict[UUID, set[UUID]],
    ) -> dict[UUID, dict[UUID, model.CaseTypeShareAbac]]:
        """Intersect organization and user case-sharing rights.

        Args:
            organization_share_case_policies: Organization-level sharing limits.
            user_share_case_policies: User-level sharing limits.
            case_type_set_member_map: Case types belonging to each case type set.

        Returns:
            Nonempty sharing rights shared by both policy levels.
        """
        dict1: dict[UUID, dict[UUID, model.CaseTypeShareAbac]] = (
            AbacService._get_share_dict(
                organization_share_case_policies,  # type: ignore[arg-type]
                case_type_set_member_map,
            )
        )
        dict2: dict[UUID, dict[UUID, model.CaseTypeShareAbac]] = (
            AbacService._get_share_dict(
                user_share_case_policies,  # type: ignore[arg-type]
                case_type_set_member_map,
            )
        )
        dict3: dict[UUID, dict[UUID, model.CaseTypeShareAbac]] = {}

        for case_type_id in set(dict1.keys()) & set(dict2.keys()):
            dict3[case_type_id] = {}
            data1 = dict1[case_type_id]
            data2 = dict2[case_type_id]
            for data_collection_id in set(data1.keys()) & set(data2.keys()):
                # Get both share case policies
                x = dict1[case_type_id][data_collection_id]
                y = dict2[case_type_id][data_collection_id]
                # Create the CaseTypeShareAbac object with the intersection of the
                # rights
                dict3[case_type_id][data_collection_id] = model.CaseTypeShareAbac(
                    case_type_id=case_type_id,
                    data_collection_id=data_collection_id,
                    add_case_from_data_collection_ids=x.add_case_from_data_collection_ids
                    & y.add_case_from_data_collection_ids,
                    remove_case_from_data_collection_ids=x.remove_case_from_data_collection_ids
                    & y.remove_case_from_data_collection_ids,
                    add_case_set_from_data_collection_ids=x.add_case_set_from_data_collection_ids
                    & y.add_case_set_from_data_collection_ids,
                    remove_case_set_from_data_collection_ids=x.remove_case_set_from_data_collection_ids
                    & y.remove_case_set_from_data_collection_ids,
                )
        # Remove any CaseTypeShareAbac objects with no rights
        for case_type_id, data_by_collection in dict3.items():
            to_pop_data_collection_ids = {
                x for x, y in data_by_collection.items() if not y.has_any_rights()
            }
            for data_collection_id in to_pop_data_collection_ids:
                data_by_collection.pop(data_collection_id)
        return dict3

"""Implement commondb organization, invitation, and user lifecycle operations."""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar
from uuid import UUID

from cachetools import TTLCache, cached

from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.commondb.domain import command, model
from gen_epix.commondb.domain.service.organization import BaseOrganizationService
from gen_epix.fastapp import Command, CrudOperation, exc
from gen_epix.fastapp.app import App
from gen_epix.fastapp.model import CrudCommand


class OrganizationService(BaseOrganizationService):
    """Encapsulates handling of organization records, invitations, user updates, and anonymization.

    Attributes:
        DEFAULT_USER_INVITATION_TIME_TO_LIVE: Lifetime in seconds of a keyed
            invitation when service.organization.props does not set one.
        DEFAULT_OPEN_USER_INVITATION_TIME_TO_LIVE: Lifetime in seconds of an
            open invitation when service.organization.props does not set one.
        MAX_TIME_TO_LIVE: Largest lifetime in seconds that the service accepts.
    """

    DEFAULT_USER_INVITATION_TIME_TO_LIVE: ClassVar[int] = 7 * 24 * 3600  # 7 days
    DEFAULT_OPEN_USER_INVITATION_TIME_TO_LIVE: ClassVar[int] = 3 * 24 * 3600  # 3 days

    # Technical limit, not a policy cap: invite_user adds the lifetime to the
    # current time, and the result must stay below datetime.max (year 9999).
    # A fixed bound, not one checked at startup, keeps every accepted value
    # safe for invitations issued until about the year 9000.
    MAX_TIME_TO_LIVE: ClassVar[int] = 1000 * 365 * 24 * 3600

    CACHE_INVALIDATION_COMMANDS: ClassVar[tuple[type[Command], ...]] = (
        command.UserCrudCommand,
        command.UpdateUserCommand,
    )
    _RETRIEVE_USER_BY_KEY_CACHE: ClassVar[TTLCache] = TTLCache(maxsize=1000, ttl=60)

    def __init__(
        self,
        app: App,
        user_invitation_time_to_live: int | str | None = None,
        open_user_invitation_time_to_live: int | str | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize invitation lifetimes, mapped user models and cache invalidation.

        Args:
            app: Application that owns this service.
            user_invitation_time_to_live: Lifetime in seconds of a keyed
                invitation, i.e. one that only the user with that key can
                accept. A string must hold an integer. None selects
                DEFAULT_USER_INVITATION_TIME_TO_LIVE.
            open_user_invitation_time_to_live: Lifetime in seconds of an open
                invitation, i.e. one without a key that any user who can sign in
                can accept. A string must hold an integer. None selects
                DEFAULT_OPEN_USER_INVITATION_TIME_TO_LIVE.
            **kwargs: Additional base-service configuration.

        Raises:
            InitializationServiceError: If a lifetime is not a positive integer
                number of seconds of at most MAX_TIME_TO_LIVE.
        """
        self._user_invitation_time_to_live: int = self._parse_time_to_live(
            "user_invitation_time_to_live",
            user_invitation_time_to_live,
            self.DEFAULT_USER_INVITATION_TIME_TO_LIVE,
        )
        self._open_user_invitation_time_to_live: int = self._parse_time_to_live(
            "open_user_invitation_time_to_live",
            open_user_invitation_time_to_live,
            self.DEFAULT_OPEN_USER_INVITATION_TIME_TO_LIVE,
        )
        super().__init__(app, **kwargs)

        for command_class in self.CACHE_INVALIDATION_COMMANDS:
            app.register_cache_invalidator(command_class, self._invalidate_cache)
            app.set_auto_invalidate_cache(command_class, True)

        app_impl: AppImplDetails = app.impl
        self.user_class: type[model.User] = app_impl.get_mapped_class(model.User)
        self.user_invitation_class: type[model.UserInvitation] = (
            app_impl.get_mapped_class(model.UserInvitation)
        )
        self.user_invitation_constraints_class: type[
            model.UserInvitationConstraints
        ] = app_impl.get_mapped_class(model.UserInvitationConstraints)

    @staticmethod
    def _parse_time_to_live(name: str, value: object, default: int) -> int:
        """Validate a configured invitation lifetime and convert it to seconds.

        Args:
            name: Name of the setting under service.organization.props, used in
                the error message.
            value: Configured value: None, an int, or a string that holds an
                integer.
            default: Lifetime in seconds to use when value is None.

        Returns:
            The lifetime in seconds.

        Raises:
            InitializationServiceError: If value is a bool, a float, another
                type, or a string that does not hold an integer, or if the
                lifetime is not positive or exceeds MAX_TIME_TO_LIVE.
        """
        if value is None:
            return default
        try:
            time_to_live = OrganizationService._convert_time_to_live(value)
        except (ValueError, TypeError, OverflowError) as exception:
            raise exc.InitializationServiceError(
                "c269307e",
                f"Invalid value for service.organization.props.{name}: "
                f"{value!r} is not an integer number of seconds",
            ) from exception
        if time_to_live <= 0:
            raise exc.InitializationServiceError(
                "1a03ed8d",
                f"Invalid value for service.organization.props.{name}: "
                f"{time_to_live} must be greater than 0",
            )
        if time_to_live > OrganizationService.MAX_TIME_TO_LIVE:
            raise exc.InitializationServiceError(
                "b0847ee5",
                f"Invalid value for service.organization.props.{name}: "
                f"{time_to_live} exceeds the technical maximum of "
                f"{OrganizationService.MAX_TIME_TO_LIVE}",
            )
        return time_to_live

    @staticmethod
    def _convert_time_to_live(value: object) -> int:
        """Convert an int, or a string that holds an integer, to an int.

        Args:
            value: Value to convert.

        Returns:
            The integer value.

        Raises:
            TypeError: If value is a bool or neither an int nor a string.
            ValueError: If value is a string that does not hold an integer.
        """
        # bool is a subclass of int, so reject it before the int check
        if isinstance(value, bool):
            raise TypeError(f"Expected an integer, got a bool: {value!r}")
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped_value = value.strip()
            if not re.fullmatch("-?[0-9]+", stripped_value):
                raise ValueError(f"Expected an integer string, got {value!r}")
            return int(stripped_value)
        raise TypeError(f"Expected an integer, got {type(value).__name__}")

    def crud(
        self,
        cmd: CrudCommand,
    ) -> Any:
        """Execute CRUD while preventing root users from deleting themselves or home.

        Args:
            cmd: CRUD command to dispatch to the base service.

        Returns:
            Result from the base CRUD operation.

        Raises:
            UnauthorizedAuthError: If a root user deletes itself or its organization.
            NotImplementedError: If a root-user deletion operation is unsupported.
        """
        # ABAC: ROOT may not delete self or own organization
        if (
            issubclass(
                type(cmd), (command.UserCrudCommand, command.OrganizationCrudCommand)
            )
            and cmd.is_delete()
            and cmd.user
            and self.app.user_manager.is_root_user(cmd.user)
        ):
            user: model.User = cmd.user  # type: ignore[assignment]
            is_delete_user = issubclass(type(cmd), command.UserCrudCommand)
            id_ = user.id if is_delete_user else user.organization_id
            raise_error = False
            if cmd.is_delete_all():
                raise_error = True
            elif cmd.operation == CrudOperation.DELETE_ONE:
                raise_error = id_ == cmd.obj_ids
            elif cmd.operation == CrudOperation.DELETE_SOME:
                raise_error = id_ in cmd.obj_ids  # type: ignore[operator]
            else:
                raise NotImplementedError(
                    f"Unsupported delete operation: {cmd.operation}"
                )
            if raise_error:
                raise exc.UnauthorizedAuthError(
                    "4fc118ef",
                    f"Root user may not delete {'self' if is_delete_user else 'own organization'}",
                )

        return super().crud(cmd)

    def _invalidate_cache(self, _cmd: Command) -> None:
        """Clear cached user-key lookups after organization state changes.

        Args:
            _cmd: Completed command that triggered cache invalidation.
        """
        self.retrieve_user_by_key.cache_clear()

    @cached(cache=_RETRIEVE_USER_BY_KEY_CACHE)
    def retrieve_user_by_key(self, user_key: str) -> model.User:
        """Retrieve and cache a user by normalized key.

        Args:
            user_key: User key to resolve.

        Returns:
            Matching persisted user.
        """
        with self.repository.uow() as uow:
            return self.repository.retrieve_user_by_key(uow, user_key)

    def invite_user(
        self,
        cmd: command.InviteUserCommand,
    ) -> model.UserInvitation:
        """Create an invitation after validating the inviter and target organization.

        Replaces prior key-based invitations for the same user key. The
        invitation expires after the configured lifetime: the open invitation
        lifetime when the command has no key, otherwise the keyed invitation
        lifetime.

        Args:
            cmd: Invitation command containing the target key, roles, and organization.

        Returns:
            Newly persisted user invitation.

        Raises:
            UnauthorizedAuthError: If the command user or user ID is absent.
            UserAlreadyExistsAuthError: If the target key identifies an existing user.
            InvalidIdsError: If the target organization does not exist.
        """
        user = cmd.user
        if user is None:
            raise exc.UnauthorizedAuthError("97e65b72", "Command has no user")
        if user.id is None:
            raise exc.UnauthorizedAuthError("bc8feeed", "User has no ID")
        key = cmd.key
        description = cmd.description
        initial_roles = cmd.roles
        organization_id = cmd.organization_id

        with self.repository.uow() as uow:
            # Verify if user already exists (only applicable when key is provided)
            if key is not None:
                is_existing_user = self.app.user_manager.is_existing_user_by_key(
                    key, uow
                )
                if is_existing_user:
                    if self._logger:
                        self._logger.info(
                            self.create_log_message(
                                "acba1a0e",
                                f"User {key} already exists",
                            )
                        )
                    raise exc.UserAlreadyExistsAuthError(
                        "7ca0dc91", "User already exists"
                    )

            is_existing_organization: bool = self.repository.crud(
                uow,
                user.id,
                model.Organization,
                CrudOperation.EXISTS_ONE,
                obj_ids=organization_id,
            )
            if not is_existing_organization:
                if self._logger:
                    self._logger.info(
                        self.create_log_message(
                            "cdf1b633",
                            f"Organization id {organization_id} does not exist",
                        )
                    )
                raise exc.InvalidIdsError("639bd55b", "Organization does not exist")

            # Verify if invitation(s) already exist for this key, and delete those.
            # Only applicable when key is provided; keyless invitations are not deduplicated.
            # TODO: Must be done within the same session to be safe,
            # so requires specific repository method
            if key is not None:
                user_invitations: list[model.UserInvitation] = self.repository.crud(
                    uow,
                    user.id,
                    self.user_invitation_class,
                    CrudOperation.READ_ALL,
                )
                user_invitations = [x for x in user_invitations if x.key == key]
                if user_invitations:
                    self.repository.crud(
                        uow,
                        user.id,
                        self.user_invitation_class,
                        CrudOperation.DELETE_SOME,
                        obj_ids=[x.id for x in user_invitations],
                    )
            # Create user invitation; an open invitation (no key) has its own lifetime
            time_to_live = (
                self._open_user_invitation_time_to_live
                if key is None
                else self._user_invitation_time_to_live
            )
            user_invitation = self.user_invitation_class(
                id=self.generate_id(),  # type: ignore[arg-type]
                key=key,
                email=cmd.email,
                name=cmd.name,
                description=description,
                roles=initial_roles,
                organization_id=organization_id,
                invited_by_user_id=user.id,
                token=self.generate_user_invitation_token(),
                expires_at=datetime.now(timezone.utc) + timedelta(seconds=time_to_live),
            )
            user_invitation_in_db: model.UserInvitation = self.repository.crud(
                uow,
                user.id,
                self.user_invitation_class,
                CrudOperation.CREATE_ONE,
                objs=user_invitation,
            )
        return user_invitation_in_db

    def retrieve_invite_user_constraints(
        self, cmd: command.RetrieveInviteUserConstraintsCommand
    ) -> model.UserInvitationConstraints:
        """Retrieve roles and organizations available for a user invitation.

        Args:
            cmd: Command carrying the prospective inviter.

        Returns:
            Invitation constraints derived from ABAC and RBAC service results.
        """
        sub_cmd = command.RetrieveOrganizationsUnderAdminCommand(user=cmd.user)
        sub_cmd._policies = cmd._policies
        organization_ids = self.app.handle(sub_cmd)
        roles = self.app.handle(command.RetrieveSubRolesCommand(user=cmd.user))
        return self.user_invitation_constraints_class(
            organization_ids=organization_ids,
            roles=roles,
        )

    def retrieve_own_user(self, cmd: command.RetrieveOwnUserCommand) -> model.User:
        """Retrieve the command's authenticated user.

        Args:
            cmd: Command carrying the user that is requested.

        Returns:
            The user the command is executed as.

        Raises:
            UnauthorizedAuthError: If the command has no authenticated user.
        """
        if cmd.user is None:
            raise exc.UnauthorizedAuthError(
                "c3b5a2d7", "Command has no authenticated user"
            )
        return cmd.user

    @staticmethod
    def _classify_invitation_for_registration(
        invitation: model.UserInvitation,
        user_key: str,
        token: str,
        now: datetime,
    ) -> tuple[bool, bool]:
        """Return whether an invitation is a candidate and should be deleted."""
        expires_at = invitation.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return False, True
        if invitation.token == token:
            if invitation.key is None or invitation.key == user_key:
                return True, False
            return False, True
        if invitation.key is not None and invitation.key == user_key:
            return False, True
        return False, False

    def register_invited_user(
        self, cmd: command.RegisterInvitedUserCommand
    ) -> model.User:
        """Register an invited user and consume related active and expired invitations.

        Args:
            cmd: Registration command containing the new user and invitation token.

        Returns:
            Newly persisted user with invitation-supplied roles and organization.

        Raises:
            AssertionError: If the command has no user.
            InvalidArgumentsError: If the application has no user manager.
            ServiceException: If multiple valid invitations share the supplied token.
            UnauthorizedAuthError: If no valid invitation matches the user and token.
        """
        new_user = cmd.user
        if new_user is None:
            # Should not happen
            raise AssertionError("Command has no user")
        if not self.app.user_manager:
            raise exc.InvalidArgumentsError("20c89b79", "User manager not set")

        with self.repository.uow() as uow:
            # Get possible user invitations
            user_invitations: list[model.UserInvitation] = self.repository.crud(
                uow,
                None,
                self.user_invitation_class,
                CrudOperation.READ_ALL,
            )
            now = datetime.now(timezone.utc)

            # Keep invitations that are not expired and either have no key
            # (open invites) or have a key matching the registering user.
            to_delete_user_invitation_ids: list[UUID] = []
            selected_user_invitation: model.UserInvitation | None = None
            for user_invitation in user_invitations:
                assert user_invitation.id is not None
                is_candidate, should_delete = (
                    self._classify_invitation_for_registration(
                        user_invitation, new_user.key, cmd.token, now
                    )
                )
                if is_candidate:
                    if selected_user_invitation:
                        raise exc.ServiceException(
                            "c6348285",
                            f"Multiple open invitations found for token {cmd.token}",
                        )
                    selected_user_invitation = user_invitation
                elif should_delete:
                    to_delete_user_invitation_ids.append(user_invitation.id)

            # Handle case where no valid invitation is found
            if not selected_user_invitation:
                raise exc.UnauthorizedAuthError(
                    "349c4bc0",
                    f"No valid invitations found for user {new_user.key} and token {cmd.token}",
                )

            # Add selected invitation to list of invitations to delete, to prevent reuse of the same invitation
            assert selected_user_invitation.id is not None
            to_delete_user_invitation_ids.append(selected_user_invitation.id)

            # Set new user properties
            new_user.description = selected_user_invitation.description
            new_user.roles = selected_user_invitation.roles
            new_user.organization_id = selected_user_invitation.organization_id

            # Create user
            # TODO: user_manager.create_new_user_from_token duplicates some of the logic above and should be refactored to avoid this duplication and potential inconsistencies
            user_in_db: model.User = self.app.user_manager.create_new_user_from_token(  # type: ignore[assignment]
                new_user,
                selected_user_invitation.token,
                description=selected_user_invitation.description,
                created_by_user_id=selected_user_invitation.invited_by_user_id,
                roles=selected_user_invitation.roles,
            )

            # Delete invitations
            self.repository.crud(
                uow,
                None,
                self.user_invitation_class,
                CrudOperation.DELETE_SOME,
                obj_ids=to_delete_user_invitation_ids,
            )

        return user_in_db

    def update_user(
        self,
        cmd: command.UpdateUserCommand,
    ) -> model.User:
        """Update a user's active state, roles, and organization membership.

        Args:
            cmd: Command carrying the target user ID and replacement field values.

        Returns:
            Updated user, or the original user when no values change.

        Raises:
            InvalidArgumentsError: If roles are explicitly set to an empty set.
        """
        assert cmd.user
        if cmd.roles is not None and len(cmd.roles) == 0:
            raise exc.InvalidArgumentsError("8ac5ab63", "Roles cannot be empty")
        with self.repository.uow() as uow:
            tgt_user: model.User = self.repository.crud(
                uow,
                cmd.user.id,
                self.user_class,
                CrudOperation.READ_ONE,
                obj_ids=cmd.tgt_user_id,
            )
            is_active = tgt_user.is_active if cmd.is_active is None else cmd.is_active
            roles = tgt_user.roles if cmd.roles is None else cmd.roles
            organization_id = (
                tgt_user.organization_id
                if cmd.organization_id is None
                else cmd.organization_id
            )
            # Special case: no updates
            if (
                tgt_user.is_active == is_active
                and tgt_user.roles == roles
                and tgt_user.organization_id == organization_id
            ):
                return tgt_user
            # Check if organization_id exists
            if tgt_user.organization_id != organization_id:
                self.repository.crud(
                    uow,
                    cmd.user.id,
                    model.Organization,
                    CrudOperation.READ_ONE,
                    obj_ids=organization_id,
                )
            # Update user
            tgt_user.is_active = is_active
            tgt_user.roles = roles
            tgt_user.organization_id = organization_id

            if tgt_user.created_at is None:
                tgt_user.created_at = tgt_user.modified_at
            updated_tgt_user: model.User = self.repository.crud(
                uow,
                cmd.user.id,
                self.user_class,
                CrudOperation.UPDATE_ONE,
                objs=tgt_user,
            )

        return updated_tgt_user

    def retrieve_organization_contacts(
        self,
        cmd: command.RetrieveOrganizationContactsCommand,
    ) -> model.OrganizationContacts:
        """Retrieve an organization with its sites and associated contacts.

        Args:
            cmd: Command identifying the organization to retrieve.

        Returns:
            Organization, its sites, and contacts belonging to those sites.
        """
        user, repository = self._get_user_and_repository(cmd)

        sites: list[model.Site]
        contacts: list[model.Contact]
        with repository.uow() as uow:
            organization: model.Organization = repository.crud(
                uow,
                user.id,
                model.Organization,
                CrudOperation.READ_ONE,
                obj_ids=cmd.organization_id,
            )

            sites = repository.crud(
                uow,
                user.id,
                model.Site,
                CrudOperation.READ_ALL,
            )
            contacts = repository.crud(
                uow,
                user.id,
                model.Contact,
                CrudOperation.READ_ALL,
            )
            organization_id = cmd.organization_id
            sites = [x for x in sites if x.organization_id == organization_id]
            site_ids = {x.id for x in sites}
            contacts = [x for x in contacts if x.site_id in site_ids]

        return model.OrganizationContacts(
            organization=organization,
            sites=sites,
            contacts=contacts,
        )

    def anonymize_user(self, cmd: command.AnonymizeUserCommand) -> model.User:
        """Anonymize a target user and deactivate their account.

        Args:
            cmd: Command identifying the target user to anonymize.

        Returns:
            Persisted anonymized user.

        Raises:
            UnauthorizedAuthError: If a user attempts to anonymize themselves.
        """
        user, repository = self._get_user_and_repository(cmd)
        assert isinstance(user, model.User)
        if user.id == cmd.tgt_user_id:
            raise exc.UnauthorizedAuthError(
                "f3c1e2d0", "User may not anonymize themselves"
            )

        with repository.uow() as uow:
            tgt_user: model.User = repository.crud(
                uow,
                user.id,
                self.user_class,
                CrudOperation.READ_ONE,
                obj_ids=cmd.tgt_user_id,
            )
            # Set the key to the user_id and the rest to None
            tgt_user.key = f"{cmd.tgt_user_id}"
            tgt_user.name = None
            tgt_user.email = None
            tgt_user.description = None
            tgt_user.is_active = False

            anonymized_user: model.User = repository.crud(
                uow,
                user.id,
                self.user_class,
                CrudOperation.UPDATE_ONE,
                objs=tgt_user,
            )

        return anonymized_user

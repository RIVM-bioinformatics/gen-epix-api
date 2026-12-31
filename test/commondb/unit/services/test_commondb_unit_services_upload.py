"""
Unit tests for commondb upload services.

The tests make use of the Parent, Child1, and Child2 and derived models defined in
model.py and focus on verifying the upload logic.

The tests handle all of the following upload scenarios, as well as any relevant
combinations thereof:
1 Existence of parent and/or child objects in the repository
1.1 ID not provided or NULL_ID: object does not exist and needs to be created
1.2 ID provided by batch creator (new_id): object does not (yet) exist in the repository — create with that ID
2 Provision of child objects (all need to be created/updated)
2.1 Parent without any Child1 or Child2 objects
2.2 Parent with Child1 objects only
2.3 Parent with Child2 objects only
2.4 Parent with both Child1 and Child2 objects
3 Links to reference data in child objects
3.1 Child object with reference data model ID (any except NULL_ID) and no code
3.1.1 Reference model ID not found: error
3.1.2 Reference model ID found: no issue
3.2 Child object with reference data model code and no ID (or NULL_ID)
3.2.1 Reference model code not found: error
3.2.2 Reference model code found: set reference model ID in Child object
3.3 Child object with both reference model ID (any except NULL_ID) and reference model code
3.3.1 Reference model ID and code do not match: error
3.3.2 Reference model ID and code match: no issue
3.4 Child2 object with no ID (or NULL_ID) and no code (reference is optional for Child2)
3.4.1 NULL_ID provided: error since eventual reference ID cannot be NULL_ID
3.4.2 NULL_ID not provided: no issue
4 Parent link in child objects
4.1 NULL_ID: not provided, parent object's ID (after creation, if applicable) to be set during upload
4.2 Actual parent ID
4.2.1 Parent does not exist yet or has different ID: error
4.2.2 Parent exists with that ID: no issue
5 Field mutability for parent and child objects that are already stored and will therefore be updated
5.1: Field that is always mutable
5.1.1: Single value field: field is set to new value
5.1.2: List field: field is set to new list of values
5.1.3: Dict field: individual keys in dict are updated/added/removed:
5.1.3.1 New key, new value not None: add key/value
5.1.3.2 New key, new value is None: do not add key
5.1.3.3 Existing key, new value not None: update key to new value
5.1.3.4 Existing key, new value is None: remove key
5.2: Field that is mutable if empty
5.2.1: Stored value is empty (None, empty list, empty dict): field is set to new value
5.2.2: Stored value is not empty, new value is empty: no issue
5.2.3: Stored value is not empty, new value is not empty: error
5.2.4: Stored UUID value is not empty, new value is NULL_ID: no error (NULL_ID = "not specified")
6 Provision of Identifiers for parent objects (use IdentifierType=PERSON for testing purposes)
6.1 No Identifiers provided: no issue
6.2 One Identifier provided
6.2.1 Existing Identifier i.e. (identifier_issuer, external_id) combination exists already
6.2.1.1 Parent ID None or NULL_ID: set parent ID in upload result
6.2.1.2 Parent ID provided
6.2.1.2.1 Same as existing Identifiers' parent ID: no issue
6.2.1.2.2 Different from existing Identifiers' parent ID: error
6.2.2 New Identifier i.e. (identifier_issuer, external_id) combination does not exist yet for this parent: create new Identifier once parent ID is known
6.2.3 Multiple Identifiers provided
6.2.3.1 Some existing Identifiers: must all point to the same parent ID AND same restrictions as 6.2 per Identifier
6.2.3.2 All new Identifiers: create new Identifiers once parent ID is known
6.3 Identifier issuer invalid
6.3.1 Identifier issuer ID (any except NULL_ID) provided and not found: error
6.3.2 Identifier issuer code provided and not found: error
6.3.3 Both identifier issuer ID (any except NULL_ID) and code provided and do not match: error
7 Upload command on_exists and on_new values
7.1 on_exists=ERROR: error if any existing object
7.2 on_exists=SKIP: skip any existing object, do not update
7.3 on_exists=UPDATE: update any existing object
7.4 on_new=CREATE: create any new object with provided ID (default)
7.5 on_new=SKIP: skip any new object, do not create
7.6 on_new=ERROR: error if any new object
8 Parametrized batch sizes
8.1 Batch of n new parent objects
8.2 Parent with n child objects
9 Identifiers for Child2 objects
9.1 No Identifiers provided: no issue
9.2 One Identifier provided
9.2.1 Existing Identifier i.e. (identifier_issuer, external_id) combination exists already
9.2.1.1 Child2 ID None or NULL_ID: set child2 ID in upload result
9.2.1.2 Child2 ID provided
9.2.1.2.1 Same as existing Identifiers' child2 ID: no issue
9.2.1.2.2 Different from existing Identifiers' child2 ID: error
9.2.2 New Identifier i.e. (identifier_issuer, external_id) combination does not exist yet for this child2: create new Identifier once child2 ID is known
9.2.3 Multiple Identifiers provided
9.2.3.1 Some existing Identifiers: must all point to the same child2 ID AND same restrictions as 9.2 per Identifier
9.2.3.2 All new Identifiers: create new Identifiers once child2 ID is known
9.3 Identifier issuer invalid
9.3.1 Identifier issuer ID (any except NULL_ID) provided and not found: error
9.3.2 Identifier issuer code provided and not found: error
9.3.3 Both identifier issuer ID (any except NULL_ID) and code provided and do not match: error
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain import command as command_module
from gen_epix.commondb.domain import exc
from gen_epix.commondb.domain.enum import Role, RoleSet, UploadAction
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.organization import (
    IdentifierForUpload,
    IdentifierIssuer,
    User,
)
from gen_epix.commondb.domain.model.upload import (
    BaseBatchUploadResult,
    ParentUploadResult,
    UploadResult,
)
from gen_epix.commondb.services.upload import BatchUploader
from gen_epix.etl.enum import EtlStatus, EtlStatusSet
from gen_epix.fastapp.app import App
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.exc import DuplicateIdsError
from gen_epix.fastapp.model import Model, ModelFieldProps
from gen_epix.fastapp.service import BaseService
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from test.commondb.unit.upload.model import (
    Child1,
    Child1ForUpload,
    Child2,
    Child2ForUpload,
    Child2Identifier,
    Parent,
    ParentBatchForUpload,
    ParentBatchUploader,
    ParentBatchUploadResult,
    ParentForUpload,
    ParentIdentifier,
    Ref1,
    Ref2,
    UploadParentsCommand,
)
from test.commondb.unit.upload.model import (
    ParentUploadResult as FixtureParentUploadResult,
)
from test.util.mock_compat import Mock


class BaseUploadTestCase:
    """Base test case with common fixtures and utilities."""

    def setup_method(self) -> None:
        """Set up test fixtures."""
        # Test user
        self.user = User(
            id=uuid4(),
            key="test@example.com",
            email="test@example.com",
            roles={Role.APP_ADMIN.value},
            organization_id=uuid4(),
            is_active=True,
        )

        # Test IDs
        self.parent_id = UUID("550e8400-e29b-41d4-a716-446655440001")
        self.child1_id = UUID("550e8400-e29b-41d4-a716-446655440002")
        self.child2_id = UUID("550e8400-e29b-41d4-a716-446655440003")
        self.ref1_id = UUID("550e8400-e29b-41d4-a716-446655440004")
        self.ref2_id = UUID("550e8400-e29b-41d4-a716-446655440005")
        self.identifier_issuer_id = UUID("550e8400-e29b-41d4-a716-446655440006")
        self.identifier_issuer_id2 = UUID("550e8400-e29b-41d4-a716-446655440007")
        self.identifier_issuer_code = "test_issuer"
        self.identifier_issuer_code2 = "test_issuer2"
        self.identifier_issuer = IdentifierIssuer(
            id=self.identifier_issuer_id,
            code=self.identifier_issuer_code,
            name="Test Issuer",
        )
        self.identifier_issuer2 = IdentifierIssuer(
            id=self.identifier_issuer_id2,
            code=self.identifier_issuer_code2,
            name="Test Issuer 2",
        )
        self.random_ids = [
            UUID("550e8400-e29b-41d4-a716-446655440010"),
            UUID("550e8400-e29b-41d4-a716-446655440011"),
            UUID("550e8400-e29b-41d4-a716-446655440012"),
            UUID("550e8400-e29b-41d4-a716-446655440013"),
            UUID("550e8400-e29b-41d4-a716-446655440014"),
            UUID("550e8400-e29b-41d4-a716-446655440015"),
            UUID("550e8400-e29b-41d4-a716-446655440016"),
            UUID("550e8400-e29b-41d4-a716-446655440017"),
            UUID("550e8400-e29b-41d4-a716-446655440018"),
            UUID("550e8400-e29b-41d4-a716-446655440019"),
        ]
        self.identifier_issuer_code_id_map = {
            self.identifier_issuer_code: self.identifier_issuer_id,
            self.identifier_issuer_code2: self.identifier_issuer_id2,
        }

        # Mock service
        self.service = Mock(spec=BaseService)
        self.service.generate_id = Mock(side_effect=uuid4)
        self.service.repository = Mock()
        self.service.role_set_map = {
            RoleSet.GE_ORG_USER: frozenset(
                role.value for role in RoleSet.GE_ORG_USER.value
            )
        }

        # Mock UOW context manager
        self.uow = Mock(spec=BaseUnitOfWork)
        self.uow.__enter__ = Mock(return_value=self.uow)
        self.uow.__exit__ = Mock(return_value=None)
        self.service.repository.uow.return_value = self.uow

        # Mock repository methods
        self.service.repository.crud.return_value = []
        self.service.repository.read_fields.return_value = []

        # Mock app for cross-service calls
        self.service.app = Mock(spec=App)
        self.service.app.handle.return_value = []

        self.batch_uploader = ParentBatchUploader(self.service)

    def create_parent_for_upload(
        self,
        parent_id: UUID | None = None,
        a: str = "a",
        b: list[str] | None = None,
        c: dict[str, str | None] | None = None,
        x: str | None = None,
        y: list[str] | None = None,
        z: dict[str, str | None] | None = None,
        fk_id: UUID | None = None,
        identifiers: list[IdentifierForUpload] | None = None,
        children1: list[Child1ForUpload] | None = None,
        children2: list[Child2ForUpload] | None = None,
    ) -> ParentForUpload:
        """Create a test parent for upload."""
        return ParentForUpload(
            id=parent_id or NULL_ID,
            identifiers=identifiers,
            children1=children1,
            children2=children2,
            parent=Parent(
                a=a,
                b=b or [],
                c=c or {},
                x=x,
                y=y,
                z=z,
                fk_id=fk_id,
            ),
        )

    def mock_crud_exists(self, exists: list[bool]) -> None:
        """Let EXISTS_SOME return `exists` and every other read return no objects."""

        def crud(
            uow: Any, user_id: Any, model_class: Any, operation: Any, **kwargs: Any
        ) -> list[bool]:
            return exists if operation == CrudOperation.EXISTS_SOME else []

        self.service.repository.crud.side_effect = crud

    def get_parent_from_for_upload(
        self,
        parent_for_upload: ParentForUpload,
        parent_id: UUID | None = None,
        a: str | None = None,
        b: list[str] | None = None,
        c: dict[str, str | None] | None = None,
        x: str | None = None,
        y: list[str] | None = None,
        z: dict[str, str | None] | None = None,
        fk_id: UUID | None = None,
    ) -> Parent:
        """Get the Parent model contained in a ParentForUpload model, with optional overrides."""
        parent = parent_for_upload.parent
        return Parent(
            id=parent_id or parent.parent_id if parent else None,
            a=a or parent.a if parent else None,  # type: ignore[arg-type]
            b=b or parent.b if parent else None,  # type: ignore[arg-type]
            c=c
            or (
                {}
                if parent is None or parent.c is None
                else {x: y for x, y in parent.c.items() if y is not None}
            ),
            x=x or parent.x if parent else None,
            y=y or parent.y if parent else None,
            z=z
            or (
                {}
                if parent is None or parent.z is None
                else {x: y for x, y in parent.z.items() if y is not None}
            ),
            fk_id=fk_id if fk_id is not None else (parent.fk_id if parent else None),
        )

    def create_child1_for_upload(
        self,
        child_id: UUID | None = None,
        parent_id: UUID = NULL_ID,
        ref1_id: UUID = NULL_ID,
        ref1_code: str | None = None,
        a: str = "test_a",
        b: list[str] | None = None,
        c: dict[str, str | None] | None = None,
        x: str | None = None,
        y: list[str] | None = None,
        z: dict[str, str | None] | None = None,
    ) -> Child1ForUpload:
        """Create a test child1 for upload."""
        return Child1ForUpload(
            child1_id=child_id or NULL_ID,
            parent_id=parent_id,
            ref1_id=ref1_id,
            ref1_code=ref1_code,
            a=a,
            b=b or [],
            c=c or {},
            x=x,
            y=y,
            z=z,
        )

    def create_child2_for_upload(
        self,
        child_id: UUID | None = None,
        parent_id: UUID = NULL_ID,
        ref2_id: UUID | None = NULL_ID,
        ref2_code: str | None = None,
        a: str = "test_a",
        b: list[str] | None = None,
        c: dict[str, str | None] | None = None,
        x: str | None = None,
        y: list[str] | None = None,
        z: dict[str, str | None] | None = None,
        identifiers: list[IdentifierForUpload] | None = None,
    ) -> Child2ForUpload:
        """Create a test child2 for upload."""
        return Child2ForUpload(
            child2_id=child_id or NULL_ID,
            parent_id=parent_id,
            ref2_id=ref2_id,
            ref2_code=ref2_code,
            a=a,
            b=b or [],
            c=c or {},
            x=x,
            y=y,
            z=z,
            identifiers=identifiers,  # type: ignore[call-arg]
        )

    def create_command_for_parents(
        self,
        parents: list[ParentForUpload] | ParentForUpload,
        on_exists: UploadAction = UploadAction.UPDATE,
        on_new: UploadAction = UploadAction.CREATE,
        validate_command: bool = True,
    ) -> UploadParentsCommand:
        """Create a test upload command."""
        if not isinstance(parents, list):
            parents = [parents]
        if validate_command:
            parent_batch = ParentBatchForUpload(batch_id=uuid4(), parents=parents)  # type: ignore[call-arg]
        else:
            parent_batch = ParentBatchForUpload.model_construct(
                batch_id=uuid4(), parents=parents
            )
        cmd = UploadParentsCommand(
            user=self.user,
            parent_batch=parent_batch,
            on_exists=on_exists,  # type: ignore[call-arg]
            on_new=on_new,  # type: ignore[call-arg]
        )
        return cmd

    def create_ref1(self, ref_id: UUID, code: str = "test_code") -> Ref1:
        """Create a test Ref1 object."""
        return Ref1(id=ref_id, code=code, a="test_ref_a")

    def create_ref2(self, ref_id: UUID, code: str = "test_code") -> Ref2:
        """Create a test Ref2 object."""
        return Ref2(id=ref_id, code=code, a="test_ref_a")

    def create_identifier_for_upload(
        self,
        identifier_issuer_id: UUID | None = None,
        identifier_issuer_code: str = "test_issuer",
        external_id: str = "test_external_id",
    ) -> IdentifierForUpload:
        """Create a test IdentifierForUpload object."""
        return IdentifierForUpload(
            identifier_issuer_id=identifier_issuer_id or NULL_ID,
            identifier_issuer_code=identifier_issuer_code,
            external_id=external_id,
        )

    def get_parent_identifier_from_for_upload(
        self,
        identifier_for_upload: IdentifierForUpload,
        internal_id: UUID,
        identifier_issuer_id: UUID | None = None,
        external_id: str | None = None,
    ) -> ParentIdentifier:
        """Get the ParentIdentifier model corresponding to an IdentifierForUpload model, with optional overrides."""
        return ParentIdentifier(
            identifier_issuer_id=identifier_issuer_id
            or identifier_for_upload.identifier_issuer_id,  # type: ignore[arg-type]
            external_id=external_id or identifier_for_upload.external_id,
            internal_id=internal_id,
        )

    def get_child2_identifier_from_for_upload(
        self,
        identifier_for_upload: IdentifierForUpload,
        internal_id: UUID,
        identifier_issuer_id: UUID | None = None,
        external_id: str | None = None,
    ) -> Child2Identifier:
        """Get the Child2Identifier model corresponding to an IdentifierForUpload model, with optional overrides."""
        return Child2Identifier(
            identifier_issuer_id=identifier_issuer_id
            or identifier_for_upload.identifier_issuer_id,  # type: ignore[arg-type]
            external_id=external_id or identifier_for_upload.external_id,
            internal_id=internal_id,
        )

    def upload_batch(
        self,
        cmd: UploadParentsCommand | list[ParentForUpload] | ParentForUpload,
        on_exists: UploadAction = UploadAction.UPDATE,
        on_new: UploadAction = UploadAction.CREATE,
        validate_command: bool = True,
    ) -> ParentBatchUploadResult:
        """Upload a batch of parents and return the upload result."""
        if isinstance(cmd, UploadParentsCommand):
            pass
        else:
            cmd = self.create_command_for_parents(
                cmd,
                on_exists=on_exists,
                on_new=on_new,
                validate_command=validate_command,
            )
        batch_result = self.batch_uploader.upload_batch(
            cmd,
        )
        return batch_result  # type: ignore[return-value]

    def expectBatchProcessed(self, upload_result: UploadResult) -> None:
        """Support expectBatchProcessed in the test suite."""
        if upload_result.status not in EtlStatusSet.SUCCEEDED.value:
            pytest.fail(
                f"Upload was not processed, status: {upload_result.status.value}",
            )

    def expectBatchFailed(self, upload_result: UploadResult) -> None:
        """Support expectBatchFailed in the test suite."""
        if upload_result.status not in EtlStatusSet.FAILED.value:
            pytest.fail(
                f"Upload did not fail, status: {upload_result.status.value}",
            )

    def expectHasLogCode(
        self, upload_result: UploadResult, code: list[str] | str
    ) -> None:
        """Support expectHasLogCode in the test suite."""
        if isinstance(code, str):
            code = [code]
        missing_codes = [x for x in code if not upload_result.has_log_code(x)]
        if missing_codes:
            missing_codes_str = ", ".join(missing_codes)
            if len(missing_codes) == 1:
                pytest.fail(f"Log missing for code {missing_codes_str}")
            pytest.fail(f"Logs missing for codes {missing_codes_str}")

    def expect_status_count(
        self,
        upload_result: ParentUploadResult,
        n_skipped: int = 0,
        n_created: int = 0,
        n_updated: int = 0,
        n_deleted: int = 0,
        n_failed: int = 0,
        n_pending: int = 0,
        n_processed: int = 0,
        n_mixed: int = 0,
        n_success: int = 0,
        include_self: bool = False,
    ) -> None:
        """Support expect_status_count in the test suite."""
        expected_status_count = {
            EtlStatus.SKIPPED: n_skipped,
            EtlStatus.CREATED: n_created,
            EtlStatus.UPDATED: n_updated,
            EtlStatus.DELETED: n_deleted,
            EtlStatus.FAILED: n_failed,
            EtlStatus.PENDING: n_pending,
            EtlStatus.PROCESSED: n_processed,
            EtlStatus.MIXED: n_mixed,
            EtlStatus.SUCCESS: n_success,
        }
        actual_status_count = upload_result.get_status_count(include_self=include_self)
        different_status_count = {
            (x, expected_status_count[x], actual_status_count[x])
            for x in EtlStatus
            if actual_status_count[x] != expected_status_count[x]
        }
        if different_status_count:
            different_status_count_str = ""
            different_status_count_str = ", ".join(
                f"{x[0].value} ({x[1]}/{x[2]})" for x in different_status_count
            )
            pytest.fail(
                f"Status count mismatch (expected/actual): {different_status_count_str}"
            )


@pytest.mark.scenario_ids("TC-11-13-01")
class TestRetrieveParentIdByIntraChildLinkedId(BaseUploadTestCase):
    """Tests for retrieve_parent_id_by_intra_child_linked_id helper."""

    def test_returns_empty_and_skips_query_when_no_linked_ids(self) -> None:
        """No non-null linked IDs in upload means no repository read is issued."""
        child2_for_upload = self.create_child2_for_upload(
            child_id=NULL_ID,
            ref2_id=NULL_ID,
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        cmd = self.create_command_for_parents(parent_for_upload)

        result = self.batch_uploader.retrieve_parent_id_by_intra_parent_linked_child_id(
            self.uow,
            cmd,
            from_child_class=Child2,
            from_child_link_id_field_name="ref2_id",
            to_child_class=Child2,
        )

        assert result == {}
        self.service.repository.read_fields.assert_not_called()

    def test_reads_distinct_ids_and_returns_child_parent_mapping(self) -> None:
        """Collect linked IDs from upload, query once, and map child IDs to parent IDs."""
        linked_id_1 = self.random_ids[0]
        linked_id_2 = self.random_ids[1]
        linked_id_3 = self.random_ids[3]

        parent_for_upload_1 = self.create_parent_for_upload(
            children2=[
                self.create_child2_for_upload(child_id=linked_id_1),
                self.create_child2_for_upload(child_id=linked_id_2),
            ]
        )
        parent_for_upload_2 = self.create_parent_for_upload(
            children2=[
                self.create_child2_for_upload(child_id=linked_id_3),
                self.create_child2_for_upload(child_id=NULL_ID),
            ]
        )
        cmd = self.create_command_for_parents(
            [parent_for_upload_1, parent_for_upload_2],
            validate_command=False,
        )

        self.service.repository.read_fields.return_value = [
            (linked_id_1, self.parent_id),
            (linked_id_2, self.random_ids[2]),
        ]

        result = self.batch_uploader.retrieve_parent_id_by_intra_parent_linked_child_id(
            self.uow,
            cmd,
            from_child_class=Child2,
            from_child_link_id_field_name="child2_id",
            to_child_class=Child2,
        )

        assert result == {
            linked_id_1: self.parent_id,
            linked_id_2: self.random_ids[2],
        }
        self.service.repository.read_fields.assert_called_once()
        _, _, _, fields, *_ = self.service.repository.read_fields.call_args.args
        assert fields == ["child2_id", "parent_id"]
        query_filter = self.service.repository.read_fields.call_args.kwargs["filter"]
        assert query_filter.key == "child2_id"
        assert query_filter.members == frozenset(
            {linked_id_1, linked_id_2, linked_id_3}
        )

    def test_uses_none_user_id_when_command_has_no_user(self) -> None:
        """Repository read should receive user_id=None when cmd.user is None."""
        linked_id = self.random_ids[0]
        parent_for_upload = self.create_parent_for_upload(
            children2=[self.create_child2_for_upload(child_id=linked_id)]
        )
        cmd = self.create_command_for_parents(parent_for_upload)
        cmd = cmd.model_copy(update={"user": None})

        self.service.repository.read_fields.return_value = [
            (linked_id, self.parent_id),
        ]

        _ = self.batch_uploader.retrieve_parent_id_by_intra_parent_linked_child_id(
            self.uow,
            cmd,
            from_child_class=Child2,
            from_child_link_id_field_name="child2_id",
            to_child_class=Child2,
        )

        assert self.service.repository.read_fields.call_args.args[1] is None


# Test Scenario 1: Existence of parent and/or child objects in the repository
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test1ObjectExistence(BaseUploadTestCase):
    """Test scenarios related to object existence in repository."""

    def test_1_1_parent_id_not_provided_creates_new_object(self) -> None:
        """Test 1.1: ID not provided or NULL_ID - object does not exist and needs to be created."""
        # Create upload batch
        parent = self.create_parent_for_upload()
        # Set up mocks
        created_parent_id = self.random_ids[0]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1)
        assert batch_result.parents[0].id == created_parent_id

    def test_1_2_parent_id_provided_as_new_id_succeeds(self) -> None:
        """Test 1.2: ID provided by batch creator (new_id); object does not exist yet - should be created with that ID."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [False],  # Parents exist
            [parent_for_upload.id],  # Create parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1)
        assert batch_result.parents[0].id == parent_for_upload.id


# Test Scenario 2: Provision of child objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test2ChildObjectProvision(BaseUploadTestCase):
    """Test scenarios related to providing different combinations of child objects."""

    def test_2_1_parent_without_children(self) -> None:
        """Test 2.1: Parent without any Child1 or Child2 objects."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload()
        # Set up mocks
        created_parent_id = self.random_ids[0]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1)
        assert batch_result.parents[0].id == created_parent_id

    def test_2_2_parent_with_child1_only(self) -> None:
        """Test 2.2: Parent with Child1 objects only."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        child1_for_upload = self.create_child1_for_upload(ref1_code=existing_ref1.code)
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].children1[0].id == created_child1_id  # type: ignore[index]

    def test_2_3_parent_with_child2_only(self) -> None:
        """Test 2.3: Parent with Child2 objects only."""
        # Create upload batch
        existing_ref2 = self.create_ref2(self.ref2_id, "test_ref2_code")
        child2_for_upload = self.create_child2_for_upload(ref2_code=existing_ref2.code)
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child2_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child2_id,  # ID of the newly created child2
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child2_id],  # Create children2 returned IDs
        ]
        self.service.app.handle.side_effect = [
            [existing_ref2],  # Existing Ref2 objects
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].children2[0].id == created_child2_id  # type: ignore[index]

    def test_2_4_parent_with_both_children(self) -> None:
        """Test 2.4: Parent with both Child1 and Child2 objects."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        existing_ref2 = self.create_ref2(self.ref2_id, "test_ref2_code")
        child1_for_upload = self.create_child1_for_upload(ref1_code=existing_ref1.code)
        child2_for_upload = self.create_child2_for_upload(ref2_code=existing_ref2.code)
        parent_for_upload = self.create_parent_for_upload(
            children1=[child1_for_upload], children2=[child2_for_upload]
        )
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        created_child2_id = self.random_ids[2]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
            created_child2_id,  # ID of the newly created child2
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
            [created_child2_id],  # Create children2 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        self.service.app.handle.side_effect = [
            [existing_ref2],  # Existing Ref2 objects
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=3)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].children1[0].id == created_child1_id  # type: ignore[index]
        assert batch_result.parents[0].children2[0].id == created_child2_id  # type: ignore[index]


# Test Scenario 3: Links to reference data in child objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test3ReferenceDataLinks(BaseUploadTestCase):
    """Test scenarios related to reference data linking in child objects."""

    def test_3_1_1_ref_id_provided_not_found_fails(self) -> None:
        """Test 3.1.1: Reference model ID not found - should fail."""
        # Create upload batch
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=self.random_ids[0], ref1_code=None
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        self.service.repository.read_fields.side_effect = [
            [],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_3_1_2_ref_id_provided_and_found_succeeds(self) -> None:
        """Test 3.1.2: Reference model ID found - should succeed."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=existing_ref1.id, ref1_code=None
        )  # type: ignore[arg-type]
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].children1[0].id == created_child1_id  # type: ignore[index]

    def test_3_2_1_ref_code_provided_not_found_fails(self) -> None:
        """Test 3.2.1: Reference model code not found - should fail."""
        # Create upload batch
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=NULL_ID, ref1_code="non_existent_code"
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        self.service.repository.read_fields.side_effect = [
            [],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_3_2_2_ref_code_provided_and_found_sets_id(self) -> None:
        """Test 3.2.2: Reference model code found - should succeed (and set reference model ID)."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=NULL_ID, ref1_code=existing_ref1.code
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].children1[0].id == created_child1_id  # type: ignore[index]
        assert child1_for_upload.ref1_id == self.ref1_id

    def test_3_3_1_ref_id_and_code_mismatch_fails(self) -> None:
        """Test 3.3.1: Reference model ID and code do not match but both exist - should fail."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        other_existing_ref1 = self.create_ref1(
            self.random_ids[0], "other_existing_code"
        )
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=existing_ref1.id, ref1_code=other_existing_ref1.code
        )  # type: ignore[arg-type]
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        self.service.repository.read_fields.side_effect = [
            [
                (existing_ref1.id, existing_ref1.code),
                (other_existing_ref1.id, other_existing_ref1.code),
            ],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_3_3_2_ref_id_and_code_match_succeeds(self) -> None:
        """Test 3.3.2: Reference model ID and code match - should succeed."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=existing_ref1.id, ref1_code=existing_ref1.code
        )  # type: ignore[arg-type]
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)

    def test_3_4_1_child2_null_id_no_code_provided_fails(self) -> None:
        """Test 3.4.1: Child2 with ref ID NULL_ID and no code provided - should fail since eventual reference ID cannot be NULL_ID."""
        # Create upload batch
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=NULL_ID, ref2_code=None
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_3_4_2_child2_no_id_or_code_succeeds(self) -> None:
        """Test 3.4.2: Child2 with no ID or code - should succeed (reference is optional)."""
        # Create upload batch
        child2_for_upload = self.create_child2_for_upload(ref2_id=None, ref2_code=None)
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child2_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child2_id,  # ID of the newly created child2
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child2_id],  # Create children2 returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert parent_for_upload.children2[0].ref2_id is None  # type: ignore[index]


# Test Scenario 4: Parent link in child objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test4ParentLinks(BaseUploadTestCase):
    """Test scenarios related to parent links in child objects."""

    def test_4_1_child_null_parent_id_set_during_upload(self) -> None:
        """Test 4.1: NULL_ID parent - should be set during upload."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            parent_id=NULL_ID,
            ref1_id=existing_ref1.id,  # type: ignore[arg-type]
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert parent_for_upload.children1[0].parent_id == created_parent_id  # type: ignore[index]

    def test_4_2_1_child_parent_id_parent_not_exists_fails(self) -> None:
        """Test 4.2.1: Parent does not exist or has different ID - should fail."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            parent_id=self.parent_id,
            ref1_id=existing_ref1.id,  # type: ignore[arg-type]
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, children1=[child1_for_upload]
        )
        parent_for_upload.id = self.random_ids[1]  # Different ID than child's parent_id
        # Set up mocks
        created_child1_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [False],  # Parents exist
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(
            parent_for_upload, validate_command=False
        )  # Skip command validation to allow inconsistent IDs
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_4_2_2_child_parent_id_matches_succeeds(self) -> None:
        """Test 4.2.2: Parent exists with matching ID - should succeed."""
        # Create upload batch
        existing_ref1 = self.create_ref1(self.ref1_id, "existing_code")
        child1_for_upload = self.create_child1_for_upload(
            parent_id=self.parent_id,
            ref1_id=existing_ref1.id,  # type: ignore[arg-type]
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, children1=[child1_for_upload]
        )
        existing_parent = self.get_parent_from_for_upload(parent_for_upload)
        # Set up mocks
        created_parent_id = parent_for_upload.id
        created_child1_id = self.random_ids[0]
        self.service.generate_id.side_effect = [
            created_child1_id,  # ID of the newly created child1
        ]
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [created_child1_id],  # Create children1 returned IDs
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1 (ID, code) pairs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1, n_created=1)
        assert parent_for_upload.id == created_parent_id
        assert batch_result.parents[0].children1[0].id == created_child1_id  # type: ignore[index]


# Test Scenario 5: Field mutability for stored objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test5FieldMutability(BaseUploadTestCase):
    """Test scenarios related to field mutability for existing objects."""

    def test_5_1_1_always_mutable_single_value_field(self) -> None:
        """Test 5.1.1: Always mutable single value field - should be updated."""
        # Create upload batch
        existing_value = "value"
        new_value = "new_value"
        resulting_value = new_value
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, a=new_value
        )
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, a=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.a == resulting_value

    def test_5_1_2_always_mutable_list_field(self) -> None:
        """Test 5.1.2: Always mutable list field - should be updated."""
        # Create upload batch
        existing_value = ["value1", "value2"]
        new_value = ["new_value1", "new_value2", "new_value3"]
        resulting_value = new_value
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, b=new_value
        )
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, b=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.b == resulting_value

    def test_5_1_3_1_always_mutable_dict_add_new_key(self) -> None:
        """Test 5.1.3.1: Dict field - add new key with non-None value."""
        # Create upload batch
        existing_value = {"key1": "value1", "key2": "value2"}
        new_value = {"key3": "value3"}
        resulting_value = existing_value.copy()
        resulting_value.update(new_value)
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, c=new_value
        )  # type: ignore[arg-type]
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, c=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.c == resulting_value

    def test_5_1_3_2_always_mutable_dict_new_key_none_value(self) -> None:
        """Test 5.1.3.2: Dict field - new key with None value should not be added."""
        # Create upload batch
        existing_value = {"key1": "value1", "key2": "value2"}
        new_value = {"key3": None}
        resulting_value = existing_value
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, c=new_value
        )  # type: ignore[arg-type]
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, c=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1)
        assert existing_parent.c == resulting_value

    def test_5_1_3_3_always_mutable_dict_update_existing_key(self) -> None:
        """Test 5.1.3.3: Dict field - update existing key with new value."""
        # Create upload batch
        existing_value = {"key1": "value1", "key2": "value2"}
        new_value = {"key1": "new_value1"}
        resulting_value = existing_value.copy()
        resulting_value.update(new_value)
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, c=new_value
        )  # type: ignore[arg-type]
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, c=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.c == resulting_value

    def test_5_1_3_4_always_mutable_dict_remove_existing_key(self) -> None:
        """Test 5.1.3.4: Dict field - remove existing key when new value is None."""
        # Create upload batch
        existing_value = {"key1": "value1", "key2": "value2"}
        new_value = {"key1": None}
        resulting_value = existing_value.copy()
        resulting_value.pop("key1")
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, c=new_value
        )  # type: ignore[arg-type]
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, c=existing_value
        )
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.c == resulting_value

    def test_5_2_1_mutable_if_empty_stored_empty_updated(self) -> None:
        """Test 5.2.1: Mutable if empty - stored None, new value set."""
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, x="new"
        )
        # Build existing parent with x=None independently (helper can't set x to None)
        existing_parent = Parent(parent_id=self.parent_id, a="a", b=[], c={}, x=None)
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
            [existing_parent.parent_id],  # Updated parents returned IDs
        ]
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)
        assert existing_parent.x == "new"

    def test_5_2_2_mutable_if_empty_stored_not_empty_new_empty(self) -> None:
        """Test 5.2.2: Mutable if empty - stored not empty, new None, no change."""
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, x=None
        )
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, x="existing"
        )
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1)
        assert existing_parent.x == "existing"

    def test_5_2_3_mutable_if_empty_stored_not_empty_new_not_empty_fails(self) -> None:
        """Test 5.2.3: Mutable if empty - stored not empty, new different value, error."""
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, x="new"
        )
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, x="existing"
        )
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        batch_result = self.upload_batch(parent_for_upload)
        # The error is found during verification, so nothing is upserted or rolled back
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=1)
        assert batch_result.parents[0].has_log_code("f5e09001")
        assert batch_result.has_log_code("02095f22")
        self.uow.rollback.assert_not_called()

    def test_5_2_4_immutable_uuid_null_id_treated_as_not_specified(self) -> None:
        """Test 5.2.4: Immutable UUID field - NULL_ID is treated as "not specified", no error."""
        stored_fk_id = self.random_ids[0]
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, fk_id=NULL_ID
        )
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, fk_id=stored_fk_id
        )
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1)
        assert existing_parent.fk_id == stored_fk_id


# Test Scenario 6: Identifiers for parent objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test6Identifiers(BaseUploadTestCase):
    """Test scenarios related to Identifiers for parent objects."""

    def test_6_1_no_identifiers_provided(self) -> None:
        """Test 6.1: No Identifiers provided - should succeed."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload(identifiers=None)
        # Set up mocks
        created_parent_id = self.parent_id
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create children1 returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1)

    def test_6_2_1_1_existing_identifier_null_parent_sets_id(self) -> None:
        """Test 6.2.1.1: Existing Identifier with NULL parent ID - should set parent ID."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        existing_parent_id = self.random_ids[0]
        existing_identifier = self.get_parent_identifier_from_for_upload(
            identifier, internal_id=existing_parent_id
        )
        parent_for_upload = self.create_parent_for_upload(identifiers=[identifier])
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, parent_id=existing_parent_id
        )
        # Set up mocks
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=2)
        assert batch_result.parents[0].id == existing_parent_id  # type

    def test_6_2_1_2_1_existing_identifier_same_parent_succeeds(self) -> None:
        """Test 6.2.1.2.1: Existing Identifier with same parent ID - should succeed."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        existing_parent_id = self.random_ids[0]
        existing_identifier = self.get_parent_identifier_from_for_upload(
            identifier, internal_id=existing_parent_id
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=existing_parent_id, identifiers=[identifier]
        )
        existing_parent = self.get_parent_from_for_upload(parent_for_upload)
        # Set up mocks
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=2)

    def test_6_2_1_2_2_existing_identifier_different_parent_fails(self) -> None:
        """Test 6.2.1.2.2: Existing Identifier with different parent ID - should fail."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        other_parent_id = self.random_ids[0]
        existing_parent_id = self.random_ids[1]
        existing_identifier = self.get_parent_identifier_from_for_upload(
            identifier, internal_id=other_parent_id
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=existing_parent_id, identifiers=[identifier]
        )
        existing_parent = self.get_parent_from_for_upload(parent_for_upload)
        # Set up mocks
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [True],  # Parents exist
            [existing_parent],  # Existing parents
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2)

    def test_6_2_2_new_identifier_new_parent(self) -> None:
        """Test 6.2.2: New Identifier for new parent - should succeed."""
        # Create upload batch
        identifier_for_upload = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        created_parent_id = self.random_ids[1]
        parent_for_upload = self.create_parent_for_upload(
            identifiers=[identifier_for_upload]
        )
        identifier = self.get_parent_identifier_from_for_upload(
            identifier_for_upload,
            internal_id=created_parent_id,
        )
        created_identifier_id = identifier.id
        # Set up mocks
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [],  # No existing Identifiers
            [created_identifier_id],  # Created Identifier ID
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)
        assert batch_result.parents[0].id == created_parent_id
        assert batch_result.parents[0].identifiers[0].id == created_identifier_id  # type: ignore[index]

    def test_6_2_3_1_multiple_identifiers_some_existing_same_parent(self) -> None:
        """Test 6.2.3.1: Multiple Identifiers, some existing for same parent - should succeed."""
        # Create upload batch
        identifier_for_upload1 = self.create_identifier_for_upload(
            external_id="ext_id_1", identifier_issuer_id=self.identifier_issuer_id
        )
        identifier_for_upload2 = self.create_identifier_for_upload(
            external_id="ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id,
            identifiers=[
                identifier_for_upload1,
                identifier_for_upload2,
            ],
        )
        existing_identifier1 = self.get_parent_identifier_from_for_upload(
            identifier_for_upload1,
            parent_for_upload.id,  # type: ignore[arg-type]
        )
        created_identifier2 = self.get_parent_identifier_from_for_upload(
            identifier_for_upload2,
            parent_for_upload.id,  # type: ignore[arg-type]
        )
        # Set up mocks
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [existing_identifier1],  # The existing Identifiers before creation
            [created_identifier2],
        ]
        existing_parent = self.get_parent_from_for_upload(parent_for_upload)
        self.service.repository.crud.side_effect = [
            [True],  # Parent exists
            [existing_parent],  # Return the existing parent object
        ]

        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1, n_skipped=2)

    def test_6_2_3_1_multiple_identifiers_some_existing_different_parent(self) -> None:
        """Test 6.2.3.1: Multiple Identifiers, some existing for different parent - should fail."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(
            external_id="ext_id_1", identifier_issuer_id=self.random_ids[1]
        )
        identifier2 = self.create_identifier_for_upload(
            external_id="ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        parent_for_upload = self.create_parent_for_upload(
            identifiers=[identifier1, identifier2]
        )
        different_id = self.random_ids[0]
        existing_identifier1 = self.get_parent_identifier_from_for_upload(
            identifier1,
            different_id,  # Different parent ID
        )
        # Set up mocks
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [existing_identifier1],  # The existing Identifiers
        ]

        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=2, n_pending=1)

    def test_6_2_3_2_multiple_identifiers_all_new_same_issuer(self) -> None:
        """Test 6.2.3.2: Multiple Identifiers, all new but same issuer - should fail."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(
            external_id="new_ext_id_1", identifier_issuer_id=self.identifier_issuer_id
        )
        identifier2 = self.create_identifier_for_upload(
            external_id="new_ext_id_2", identifier_issuer_id=self.identifier_issuer_id
        )
        with pytest.raises(ValueError):
            self.create_parent_for_upload(identifiers=[identifier1, identifier2])

    def test_6_2_3_2_multiple_identifiers_all_new_different_issuer(self) -> None:
        """Test 6.2.3.2: Multiple Identifiers, all new and different issuer - should succeed."""
        # Create upload batch
        identifier_for_upload1 = self.create_identifier_for_upload(
            external_id="new_ext_id_1", identifier_issuer_id=self.identifier_issuer_id
        )
        identifier_for_upload2 = self.create_identifier_for_upload(
            external_id="new_ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        parent_for_upload = self.create_parent_for_upload(
            identifiers=[
                identifier_for_upload1,
                identifier_for_upload2,
            ]
        )
        created_parent_id = self.random_ids[0]
        created_identifier1_id = self.random_ids[1]
        created_identifier2_id = self.random_ids[2]
        self.service.generate_id.side_effect = [
            created_parent_id,
            created_identifier1_id,
            created_identifier2_id,
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
        ]

        # Set up mocks
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [],  # No existing Identifiers
            [
                created_identifier1_id,
                created_identifier2_id,
            ],  # Created Identifier IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=3)

    # TODO: create tests for scenarios 6.3 on invalid identifier issuer


# Test Scenario 7: Upload command on_exists and on_new values
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test7OnExistsAndOnNewActions(BaseUploadTestCase):
    """Test scenarios related to the on_exists and on_new command parameters."""

    def test_7_1_on_exists_error_with_existing_object_fails(self) -> None:
        """Test 7.1: on_exists=ERROR with existing object - should fail."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # EXISTS_SOME: parent exists
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(
            parent_for_upload, on_exists=UploadAction.ERROR
        )
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=1)

    def test_7_2_on_exists_skip_with_existing_object_skips(self) -> None:
        """Test 7.2: on_exists=SKIP with existing object - should skip."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [True],  # EXISTS_SOME: parent exists
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload, on_exists=UploadAction.SKIP)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1)

    def test_7_3_on_exists_update_with_existing_object_updates(self) -> None:
        """Test 7.3: on_exists=UPDATE with existing object - should update."""
        # Create upload batch
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, a="new_value"
        )
        # Set up mocks
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, a="old_value"
        )
        self.service.repository.crud.side_effect = [
            [True],  # EXISTS_SOME: parent exists
            [existing_parent],  # READ_SOME: retrieve existing parent for comparison
            [self.parent_id],  # UPDATE_SOME: update returns ID
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(
            parent_for_upload, on_exists=UploadAction.UPDATE
        )
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1)

    def test_7_4_on_new_create_with_new_id_creates(self) -> None:
        """Test 7.4: on_new=CREATE with new object having provided ID - should create."""
        # Create upload batch with explicit ID that does not yet exist
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [False],  # EXISTS_SOME: parent does not exist
            [self.parent_id],  # CREATE_SOME: create returns provided ID
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload, on_new=UploadAction.CREATE)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1)

    def test_7_5_on_new_skip_with_new_id_skips(self) -> None:
        """Test 7.5: on_new=SKIP with new object having provided ID - should skip."""
        # Create upload batch with explicit ID that does not yet exist
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [False],  # EXISTS_SOME: parent does not exist
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload, on_new=UploadAction.SKIP)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_skipped=1)

    def test_7_6_on_new_error_with_new_id_fails(self) -> None:
        """Test 7.6: on_new=ERROR with new object having provided ID - should fail."""
        # Create upload batch with explicit ID that does not yet exist
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        # Set up mocks
        self.service.repository.crud.side_effect = [
            [False],  # EXISTS_SOME: parent does not exist
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload, on_new=UploadAction.ERROR)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=1)


# Test Scenario 8: Parameterized batch sizes
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test8ParameterizedBatchSizes(BaseUploadTestCase):
    """Test upload with varying batch sizes."""

    def test_8_batch_of_n_new_parents(self) -> None:
        """Test 8.1: Upload batch of n new parent objects."""
        for n_parents in [1, 3, 5]:
            self.setup_method()  # Reset mocks for each iteration
            parents_for_upload = [
                self.create_parent_for_upload() for _ in range(n_parents)
            ]
            created_ids = self.random_ids[:n_parents]
            self.service.repository.crud.side_effect = [
                created_ids,  # CREATE_SOME: create parents returns IDs
            ]
            batch_result = self.upload_batch(parents_for_upload)
            self.expectBatchProcessed(batch_result)
            self.expect_status_count(batch_result, n_created=n_parents)
            for i, created_id in enumerate(created_ids):
                assert batch_result.parents[i].id == created_id

    def test_8_parent_with_n_children(self) -> None:
        """Test 8.2: Upload parent with varying number of Child1 objects."""
        ref1_code = "test_ref1_code"
        for n_children in [0, 1, 3]:
            self.setup_method()  # Reset mocks for each iteration
            children1 = [
                self.create_child1_for_upload(ref1_code=ref1_code)
                for _ in range(n_children)
            ]
            parent_for_upload = self.create_parent_for_upload(
                children1=children1 if children1 else None,
            )
            created_parent_id = self.random_ids[0]
            created_child_ids = self.random_ids[1 : 1 + n_children]
            crud_side_effects: list[list] = [
                [created_parent_id],  # CREATE_SOME: create parent returns ID
            ]
            if n_children > 0:
                crud_side_effects.append(
                    created_child_ids
                )  # CREATE_SOME: create children returns IDs
            self.service.repository.crud.side_effect = crud_side_effects
            if n_children > 0:
                self.service.repository.read_fields.side_effect = [
                    [(self.ref1_id, ref1_code)],  # Resolve Ref1 by code
                ]
            batch_result = self.upload_batch(parent_for_upload)
            self.expectBatchProcessed(batch_result)
            self.expect_status_count(batch_result, n_created=1 + n_children)


# Test Scenario 9: Identifiers for Child2 objects
@pytest.mark.scenario_ids("TC-SEC-30-03")
class Test9Child2Identifiers(BaseUploadTestCase):
    """Test scenarios related to Identifiers for Child2 objects."""

    def test_9_1_no_identifiers_provided(self) -> None:
        """Test 9.1: No Identifiers provided for Child2 - should succeed."""
        # Create upload batch with Child2 that has no Identifiers
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=None
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child2_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child2_id,  # ID of the newly created child2
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parents returned IDs
            [created_child2_id],  # Create children2 returned IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2)

    def test_9_2_1_1_existing_identifier_null_child2_sets_id(self) -> None:
        """Test 9.2.1.1: Existing Identifier with NULL child2 ID - should set child2 ID."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        existing_child2_id = self.random_ids[0]
        existing_identifier = self.get_child2_identifier_from_for_upload(
            identifier, internal_id=existing_child2_id
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=[identifier]
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[1]
        existing_child = Child2(
            id=existing_child2_id,
            parent_id=created_parent_id,
            ref2_id=None,
            a="test_a",
            b=[],
            c={},
            x=None,
            y=None,
            z=None,
        )
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [existing_child],  # Existing child, read during verification
            [created_parent_id],  # Create parent
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_child2_id, created_parent_id)],
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1, n_skipped=2)
        assert batch_result.parents[0].children2[0].id == existing_child2_id  # type: ignore[index]

    def test_9_2_1_2_1_existing_identifier_same_child2_succeeds(self) -> None:
        """Test 9.2.1.2.1: Existing Identifier with same child2 ID - should succeed."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        existing_child2_id = self.random_ids[0]
        existing_identifier = self.get_child2_identifier_from_for_upload(
            identifier, internal_id=existing_child2_id
        )
        child2_for_upload = self.create_child2_for_upload(
            child_id=existing_child2_id,
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[1]
        existing_child = Child2(
            child2_id=existing_child2_id,
            parent_id=created_parent_id,
            ref2_id=None,
            a="test_a",
            b=[],
            c={},
            x=None,
            y=None,
            z=None,
        )
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [existing_child],  # Existing child, read during verification
            [created_parent_id],  # Create parent
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_child2_id, created_parent_id)],
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=1, n_skipped=2)

    def test_9_2_1_2_2_existing_identifier_different_child2_fails(self) -> None:
        """Test 9.2.1.2.2: Existing Identifier with different child2 ID - should fail."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        other_child2_id = self.random_ids[0]
        existing_child2_id = self.random_ids[1]
        existing_identifier = self.get_child2_identifier_from_for_upload(
            identifier, internal_id=other_child2_id
        )
        child2_for_upload = self.create_child2_for_upload(
            child_id=existing_child2_id,
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[2]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [existing_identifier],  # The existing Identifiers
        ]
        self.mock_crud_exists([True])
        self.service.repository.read_fields.side_effect = [
            [(existing_child2_id, created_parent_id)],
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=3)

    def test_9_2_2_new_identifier_new_child2(self) -> None:
        """Test 9.2.2: New Identifier for new child2 - should succeed."""
        # Create upload batch
        identifier_for_upload = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        created_parent_id = self.random_ids[0]
        created_child2_id = self.random_ids[1]
        created_identifier_id = self.random_ids[2]
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier_for_upload],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # The identifier issuers in the Identifiers
            [],  # No existing Identifiers
            [created_identifier_id],  # Created Identifier ID
        ]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_child2_id,  # ID of the newly created child2
            created_identifier_id,  # ID for child Identifier
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parent
            [created_child2_id],  # Create child2
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=3)
        assert batch_result.parents[0].children2[0].id == created_child2_id  # type: ignore[index]
        assert (
            batch_result.parents[0].children2[0].identifiers[0].id
            == created_identifier_id
        )  # type: ignore[index]

    def test_9_2_3_1_multiple_identifiers_some_existing_same_child2(self) -> None:
        """Test 9.2.3.1: Multiple Identifiers, some existing for same child2 - should succeed."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(external_id="ext_id_1")
        identifier2 = self.create_identifier_for_upload(
            external_id="ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        child2_for_upload = self.create_child2_for_upload(
            child_id=self.child2_id,
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier1, identifier2],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        existing_identifier1 = self.get_child2_identifier_from_for_upload(
            identifier1,
            self.child2_id,  # type: ignore[arg-type]
        )
        self.get_child2_identifier_from_for_upload(
            identifier2,
            self.child2_id,  # type: ignore[arg-type]
        )
        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_identifier2_id = self.random_ids[1]
        existing_child = Child2(
            child2_id=self.child2_id,
            parent_id=created_parent_id,
            ref2_id=None,
            a="test_a",
            b=[],
            c={},
            x=None,
            y=None,
            z=None,
        )
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [existing_identifier1],  # Existing Identifiers
            [created_identifier2_id],  # Created Identifier ID
        ]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
            created_identifier2_id,  # ID for child Identifier
            self.random_ids[2],  # Spare ID in case another Identifier is created
        ]
        self.service.repository.crud.side_effect = [
            [existing_child],  # Existing child, read during verification
            [created_parent_id],  # Create parent
        ]
        self.service.repository.read_fields.side_effect = [
            [(self.child2_id, created_parent_id)],
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=2, n_skipped=1, n_pending=1)

    def test_9_2_3_1_multiple_identifiers_some_existing_different_child2(self) -> None:
        """Test 9.2.3.1: Multiple Identifiers, some existing for different child2 - should fail."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(
            external_id="ext_id_1", identifier_issuer_id=self.random_ids[2]
        )
        identifier2 = self.create_identifier_for_upload(
            external_id="ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier1, identifier2],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        different_id = self.random_ids[0]
        existing_identifier1 = self.get_child2_identifier_from_for_upload(
            identifier1,
            different_id,  # Different child2 ID
        )
        # Set up mocks
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [existing_identifier1],  # The existing Identifiers
        ]
        self.service.repository.crud.side_effect = [
            [False],  # Child does not exist
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=3, n_pending=1)

    def test_9_2_3_2_multiple_identifiers_all_new_same_issuer(self) -> None:
        """Test 9.2.3.2: Multiple Identifiers all new but same issuer - should fail."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(
            external_id="new_ext_id_1", identifier_issuer_id=self.identifier_issuer_id
        )
        identifier2 = self.create_identifier_for_upload(
            external_id="new_ext_id_2", identifier_issuer_id=self.identifier_issuer_id
        )
        with pytest.raises(ValueError):
            self.create_child2_for_upload(
                ref2_id=None,
                ref2_code=None,
                identifiers=[identifier1, identifier2],
            )

    def test_9_2_3_2_multiple_identifiers_all_new_different_issuer(self) -> None:
        """Test 9.2.3.2: Multiple Identifiers all new and different issuer - should succeed."""
        # Create upload batch
        identifier1 = self.create_identifier_for_upload(
            external_id="new_ext_id_1", identifier_issuer_id=self.identifier_issuer_id
        )
        identifier2 = self.create_identifier_for_upload(
            external_id="new_ext_id_2",
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None,
            ref2_code=None,
            identifiers=[identifier1, identifier2],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        created_parent_id = self.random_ids[0]
        created_child2_id = self.random_ids[1]
        created_identifier1_id = self.random_ids[2]
        created_identifier2_id = self.random_ids[3]
        self.service.generate_id.side_effect = [
            created_parent_id,
            created_child2_id,
            created_identifier1_id,
            created_identifier2_id,
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parent
            [created_child2_id],  # Create child2
        ]
        # Set up mocks
        self.service.app.handle.side_effect = [
            [
                self.identifier_issuer,
                self.identifier_issuer2,
            ],  # The identifier issuers in the Identifiers
            [],  # No existing Identifiers
            [
                created_identifier1_id,
                created_identifier2_id,
            ],  # Created Identifier IDs
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=4)

    def test_9_3_1_identifier_issuer_id_not_found(self) -> None:
        """Test 9.3.1: Identifier issuer ID (any except NULL_ID) provided and not found - should fail."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.random_ids[0]
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=[identifier]
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[1]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [],  # No identifier issuer found
            [],  # No existing Identifiers
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=3)

    def test_9_3_2_identifier_issuer_code_not_found(self) -> None:
        """Test 9.3.2: Identifier issuer code provided and not found - should fail."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=NULL_ID, identifier_issuer_code="nonexistent_code"
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=[identifier]
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [],  # No identifier issuer found for code
            [],  # No existing Identifiers
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=3)

    def test_9_3_3_identifier_issuer_id_and_code_mismatch(self) -> None:
        """Test 9.3.3: Both identifier issuer ID and code provided but do not match - should fail."""
        # Create upload batch
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id,
            identifier_issuer_code=self.identifier_issuer_code2,
        )
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=[identifier]
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child2_for_upload])
        # Set up mocks
        created_parent_id = self.random_ids[0]
        self.service.generate_id.side_effect = [
            created_parent_id,  # ID of the newly created parent
        ]
        self.service.app.handle.side_effect = [
            [self.identifier_issuer, self.identifier_issuer2],  # Mismatched ID/code
            [],  # No existing Identifiers
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchFailed(batch_result)
        self.expect_status_count(batch_result, n_failed=3)


# Combined scenario tests
@pytest.mark.scenario_ids("TC-SEC-30-03")
class TestCombinedScenarios(BaseUploadTestCase):
    """Test combinations of different scenarios."""

    def test_parent_with_children_and_identifiers(self) -> None:
        """Test parent with both children and Identifiers."""
        # Create upload batch
        identifier = self.create_identifier_for_upload()
        identifier_id = self.random_ids[0]
        child1_for_upload = self.create_child1_for_upload(ref1_id=self.ref1_id)
        # Optional reference for Child2: use None (not NULL_ID) to avoid resolution error
        child2_for_upload = self.create_child2_for_upload(ref2_id=None, ref2_code=None)
        parent_for_upload = self.create_parent_for_upload(
            identifiers=[identifier],
            children1=[child1_for_upload],
            children2=[child2_for_upload],
        )
        # Set up mocks
        # Resolve Ref1 for Child1
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],
        ]
        # ID generation for parent and children
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        created_child2_id = self.random_ids[2]
        self.service.generate_id.side_effect = [
            created_parent_id,
            created_child1_id,
            created_child2_id,
            identifier_id,  # ID for parent Identifier
        ]
        # Create operations return IDs
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parent
            [created_child1_id],  # Create child1
            [created_child2_id],  # Create child2
        ]
        # Identifier: resolve issuer, no existing externals, then create
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # Resolve IdentifierIssuer by code
            [],  # No existing Identifiers
            [identifier_id],  # Created Identifier ID
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=4)

    def test_update_existing_parent_with_new_children(self) -> None:
        """Test updating an existing parent with new child objects."""
        # Create upload batch
        child1_for_upload = self.create_child1_for_upload(ref1_id=self.ref1_id)
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id, children1=[child1_for_upload]
        )
        # Set up mocks
        existing_parent = self.get_parent_from_for_upload(
            parent_for_upload, a="existing"
        )
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        created_child1_id = self.random_ids[0]
        self.service.repository.crud.side_effect = [
            [True],  # EXISTS_SOME: parent exists
            [existing_parent],  # READ_SOME: retrieve existing parent for comparison
            [self.parent_id],  # UPDATE_SOME: update returns ID
            [created_child1_id],  # CREATE_SOME: create child1
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(
            parent_for_upload, on_exists=UploadAction.UPDATE
        )
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_updated=1, n_created=1)

    def test_complex_reference_resolution(self) -> None:
        """Test complex reference data resolution across multiple children."""
        # Create upload batch
        # Create children with various reference patterns
        child1_for_upload_with_id = self.create_child1_for_upload(
            ref1_id=self.ref1_id, ref1_code=None
        )
        child1_for_upload_with_code = self.create_child1_for_upload(
            ref1_id=NULL_ID, ref1_code="ref_code"
        )
        child1_for_upload_with_both = self.create_child1_for_upload(
            ref1_id=self.ref1_id, ref1_code="ref_code"
        )
        child2_for_upload_optional = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None
        )
        parent_for_upload = self.create_parent_for_upload(
            children1=[
                child1_for_upload_with_id,
                child1_for_upload_with_code,
                child1_for_upload_with_both,
            ],
            children2=[child2_for_upload_optional],
        )
        # Set up mocks
        # Resolve Ref1 by id and code for Child1 references
        existing_ref1 = self.create_ref1(self.ref1_id, "ref_code")
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],
        ]
        # Create IDs for parent and children
        created_parent_id = self.random_ids[0]
        created_child1_ids = self.random_ids[1:4]
        created_child2_id = self.random_ids[4]
        self.service.generate_id.side_effect = [
            created_parent_id,
            *created_child1_ids,
            created_child2_id,
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parent
            created_child1_ids,  # Create 3 Child1
            [created_child2_id],  # Create 1 Child2
        ]
        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        self.expect_status_count(batch_result, n_created=5)

    def test_child2_with_identifiers_and_parent_relationship(self) -> None:
        """Test Child2 with Identifiers in combination with parent relationships and other children."""
        # Create upload batch
        # Identifier for Child2
        child2_ext_id = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id
        )
        # Child2 with Identifier
        child2_for_upload = self.create_child2_for_upload(
            ref2_id=None, ref2_code=None, identifiers=[child2_ext_id]
        )
        # Child1 with reference data
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        child1_for_upload = self.create_child1_for_upload(ref1_code=existing_ref1.code)
        # Parent with both children
        parent_for_upload = self.create_parent_for_upload(
            children1=[child1_for_upload], children2=[child2_for_upload]
        )

        # Set up mocks
        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        created_child2_id = self.random_ids[2]
        created_child2_ext_id = self.random_ids[3]

        self.service.generate_id.side_effect = [
            created_parent_id,  # Parent
            created_child1_id,  # Child1
            created_child2_id,  # Child2
            created_child2_ext_id,  # Child2 Identifier
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],  # Create parent
            [created_child1_id],  # Create child1
            [created_child2_id],  # Create child2
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],  # Existing Ref1
        ]
        # Resolve identifier issuer and check for existing Identifiers
        self.service.app.handle.side_effect = [
            [self.identifier_issuer],  # Resolve IdentifierIssuer by code
            [],  # No existing Identifiers for Child2
            [created_child2_ext_id],  # Created child2 Identifier ID
        ]

        # Perform upload and verify result
        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)
        # Result: 1 parent + 1 child1 + 1 child2 + 1 child2 Identifier
        self.expect_status_count(batch_result, n_created=4)


@pytest.mark.scenario_ids("TC-11-13-01")
class TestUploadEdgeCases(BaseUploadTestCase):
    """Focused edge-case tests for upload consistency and null semantics."""

    def test_existing_identifiers_with_different_internal_ids_fail(self) -> None:
        """Multiple existing identifiers for one parent must resolve to one internal ID."""
        identifier1 = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id,
            identifier_issuer_code=self.identifier_issuer_code,
            external_id="ext_id_1",
        )
        identifier2 = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id2,
            identifier_issuer_code=self.identifier_issuer_code2,
            external_id="ext_id_2",
        )
        parent_for_upload = self.create_parent_for_upload(
            identifiers=[identifier1, identifier2]
        )
        existing_identifier1 = self.get_parent_identifier_from_for_upload(
            identifier1,
            internal_id=self.random_ids[0],
        )
        existing_identifier2 = self.get_parent_identifier_from_for_upload(
            identifier2,
            internal_id=self.random_ids[1],
        )

        self.service.app.handle.side_effect = [
            [self.identifier_issuer, self.identifier_issuer2],
            [existing_identifier1, existing_identifier2],
        ]
        self.service.repository.crud.side_effect = [
            [True],
            [],  # Stored parent, read during verification
        ]

        batch_result = self.upload_batch(parent_for_upload)

        self.expectBatchFailed(batch_result)
        identifier_results = batch_result.parents[0].identifiers or []
        assert len(identifier_results) == 2
        assert identifier_results[1].has_log_code("0561ecd7")

    def test_verify_link_id_same_service_allows_none_user(self) -> None:
        """Same-service link verification should support user=None without crashing."""
        ref1 = self.create_ref1(self.ref1_id, "ref1_code")
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=NULL_ID, ref1_code=ref1.code
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        cmd = self.create_command_for_parents(parent_for_upload)
        cmd = cmd.model_copy(update={"user": None})
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)

        self.service.repository.read_fields.return_value = [(ref1.id, ref1.code)]

        success = self.batch_uploader.verify_link_id(
            list(self.batch_uploader.parent_result_items(cmd, batch_result)),
            self.uow,
            cmd.user,
            "children1",
            "ref1_id",
            "ref1_code",
            Ref1,
            is_same_service=True,
            is_frozen=False,
        )

        assert success
        assert self.service.repository.read_fields.call_args.args[1] is None

    def test_inconsistent_child_parent_ids_fail(self) -> None:
        """Different non-null parent IDs across children in one parent should fail."""
        child1_a = self.create_child1_for_upload(
            parent_id=self.random_ids[0],
            ref1_id=self.ref1_id,
            ref1_code=None,
        )
        child1_b = self.create_child1_for_upload(
            parent_id=self.random_ids[1],
            ref1_id=self.ref1_id,
            ref1_code=None,
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=None,
            children1=[child1_a, child1_b],
        )
        cmd = self.create_command_for_parents(parent_for_upload)
        cmd = cmd.model_copy(update={"verify_only": True})

        self.service.repository.read_fields.return_value = [
            (self.ref1_id, "ref1_code"),
        ]
        self.mock_crud_exists([True])

        batch_result = self.batch_uploader.upload_batch(cmd)

        child_results = batch_result.parents[0].children1 or []
        assert len(child_results) == 2
        assert child_results[1].status == EtlStatus.FAILED
        assert child_results[1].has_log_code("13ba4246")

    def test_create_identifiers_skips_null_id_internal_id(self) -> None:
        """NULL_ID internal_id should be treated as unresolved and skipped."""
        identifier = self.create_identifier_for_upload(
            identifier_issuer_id=self.identifier_issuer_id,
            identifier_issuer_code=self.identifier_issuer_code,
            external_id="ext_null_id",
        )
        identifier_result = UploadResult(status=EtlStatus.PENDING, is_new=True)

        success = self.batch_uploader.create_identifiers(
            self.uow,
            self.user,
            ParentIdentifier,
            [
                (
                    NULL_ID,
                    [identifier],
                    [identifier_result],
                )
            ],
        )

        assert success
        self.service.app.handle.assert_not_called()

    def test_identifier_error_rolls_back_sibling_identifier_creation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An invalid pending identifier must fail the batch and roll back siblings."""
        identifiers = [
            self.create_identifier_for_upload(
                identifier_issuer_id=self.identifier_issuer_id,
                identifier_issuer_code=self.identifier_issuer_code,
                external_id="existing-but-pending",
            ),
            self.create_identifier_for_upload(
                identifier_issuer_id=self.identifier_issuer_id2,
                identifier_issuer_code=self.identifier_issuer_code2,
                external_id="new-sibling",
            ),
        ]
        parent_for_upload = self.create_parent_for_upload(identifiers=identifiers)
        cmd = self.create_command_for_parents(parent_for_upload)

        def verify_with_existing_pending_identifier(
            command: UploadParentsCommand,
            batch_result: ParentBatchUploadResult,
            uow: BaseUnitOfWork,
        ) -> bool:
            del command, uow
            identifier_results = batch_result.parents[0].identifiers
            assert identifier_results is not None
            batch_result.parents[0].is_new = True
            identifier_results[0].is_new = False
            identifier_results[1].is_new = True
            return True

        monkeypatch.setattr(
            self.batch_uploader,
            "verify_batch",
            verify_with_existing_pending_identifier,
        )
        self.service.repository.crud.return_value = [self.parent_id]
        self.service.app.handle.return_value = [self.random_ids[0]]

        batch_result = self.batch_uploader.upload_batch(cmd)

        self.expectBatchFailed(batch_result)
        identifier_results = batch_result.parents[0].identifiers
        assert identifier_results is not None
        assert identifier_results[0].has_log_code("d3ac4368")
        # Created before the rollback, so marked as rolled back
        assert identifier_results[1].status == EtlStatus.FAILED
        assert identifier_results[1].has_log_code("70eb9e8b")
        assert self.uow.rollback.called

    def test_failed_upsert_marks_parents_written_before_it_as_rolled_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A parent written before another one failed must not report CREATED."""
        self.uow.UNDOES_WRITES_ON_ROLLBACK = True
        cmd = self.create_command_for_parents(
            [self.create_parent_for_upload(), self.create_parent_for_upload()]
        )
        monkeypatch.setattr(
            self.batch_uploader, "verify_batch", lambda *args, **kwargs: True
        )

        def upsert_one_then_fail(
            command: UploadParentsCommand,
            batch_result: ParentBatchUploadResult,
            uow: BaseUnitOfWork,
        ) -> bool:
            del command, uow
            batch_result.parents[0].status = EtlStatus.CREATED
            batch_result.parents[1].add_error("test0001", "write failed")
            return False

        monkeypatch.setattr(self.batch_uploader, "upsert_batch", upsert_one_then_fail)

        batch_result = self.batch_uploader.upload_batch(cmd)

        self.expectBatchFailed(batch_result)
        assert batch_result.has_log_code("05358e8a")
        assert self.uow.rollback.called
        assert batch_result.parents[0].status == EtlStatus.FAILED
        assert batch_result.parents[0].has_log_code("70eb9e8b")
        assert not batch_result.parents[1].has_log_code("70eb9e8b")

    def test_failed_upsert_keeps_results_when_uow_cannot_roll_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A DICT write is not undone, so its result must keep reporting it."""
        self.uow.UNDOES_WRITES_ON_ROLLBACK = False
        cmd = self.create_command_for_parents(
            [self.create_parent_for_upload(), self.create_parent_for_upload()]
        )
        monkeypatch.setattr(
            self.batch_uploader, "verify_batch", lambda *args, **kwargs: True
        )

        def upsert_one_then_fail(
            command: UploadParentsCommand,
            batch_result: ParentBatchUploadResult,
            uow: BaseUnitOfWork,
        ) -> bool:
            del command, uow
            batch_result.parents[0].status = EtlStatus.CREATED
            batch_result.parents[1].add_error("test0001", "write failed")
            return False

        monkeypatch.setattr(self.batch_uploader, "upsert_batch", upsert_one_then_fail)

        batch_result = self.batch_uploader.upload_batch(cmd)

        assert batch_result.has_log_code("05358e8a")
        assert batch_result.has_log_code("b3e81f5a")
        assert not batch_result.has_log_code("7729440d")
        assert batch_result.parents[0].status == EtlStatus.CREATED
        assert not batch_result.parents[0].has_log_code("70eb9e8b")

    def test_upload_batch_requires_command_id(self) -> None:
        """Verify expected behavior for upload batch requires command id."""
        cmd = self.create_command_for_parents(
            self.create_parent_for_upload()
        ).model_copy(update={"id": None})

        with pytest.raises(exc.InvalidArgumentsError, match="cmd.id must be set"):
            self.batch_uploader.upload_batch(cmd)

    def test_prepare_parent_id_without_parent_model_skips_parent_record(self) -> None:
        """Verify expected behavior for prepare parent id without parent model skips
        parent record."""
        parent_for_upload = self.create_parent_for_upload().model_copy(
            update={"parent": None}
        )
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        cmd = self.create_command_for_parents(parent_for_upload)

        parent_id, success = self.batch_uploader._prepare_parent_id(
            cmd, parent_for_upload, parent_result
        )

        assert parent_id is None
        assert success
        assert parent_result.status == EtlStatus.SKIPPED
        assert parent_result.has_log_code("a740e288")

    @pytest.mark.parametrize(
        "action,expected_success,expected_status,error_code",
        [
            (UploadAction.ERROR, False, EtlStatus.FAILED, "eacd67d4"),
            (UploadAction.SKIP, True, EtlStatus.SKIPPED, "f457324b"),
            (UploadAction.CREATE, True, EtlStatus.PENDING, None),
        ],
        ids=["error-new-parent", "skip-new-parent", "create-new-parent"],
    )
    def test_prepare_parent_id_without_assigned_id_obeys_on_new_action(
        self,
        action: UploadAction,
        expected_success: bool,
        expected_status: EtlStatus,
        error_code: str | None,
    ) -> None:
        """Verify expected behavior for prepare parent id without assigned id obeys
        on new action."""
        parent_for_upload = self.create_parent_for_upload()
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        cmd = self.create_command_for_parents(parent_for_upload, on_new=action)

        parent_id, success = self.batch_uploader._prepare_parent_id(
            cmd, parent_for_upload, parent_result
        )

        assert parent_id is None
        assert success is expected_success
        assert parent_result.status == expected_status
        if error_code:
            assert parent_result.has_log_code(error_code)

    @pytest.mark.parametrize(
        "parent_exists,action,expected_success,expected_status,error_code",
        [
            (True, UploadAction.ERROR, False, EtlStatus.FAILED, "f2a13b7c"),
            (False, UploadAction.ERROR, False, EtlStatus.FAILED, "1ca29f8e"),
            (False, UploadAction.SKIP, True, EtlStatus.SKIPPED, "6e8ab14d"),
        ],
        ids=["existing-parent-error", "missing-parent-error", "missing-parent-skip"],
    )
    def test_inferred_parent_obeys_error_and_skip_actions(
        self,
        parent_exists: bool,
        action: UploadAction,
        expected_success: bool,
        expected_status: EtlStatus,
        error_code: str,
    ) -> None:
        """Verify expected behavior for inferred parent obeys error and skip actions."""
        parent_for_upload = self.create_parent_for_upload()
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        cmd = self.create_command_for_parents(
            parent_for_upload,
            on_exists=action if parent_exists else UploadAction.UPDATE,
            on_new=action if not parent_exists else UploadAction.CREATE,
        )
        self.service.repository.crud.return_value = [parent_exists]

        success = self.batch_uploader._resolve_parent_from_child_id(
            cmd,
            self.uow,
            self.user.id,
            parent_for_upload,
            parent_result,
            self.parent_id,
            set(),
        )

        assert success is expected_success
        assert parent_result.status == expected_status
        assert parent_result.has_log_code(error_code)
        assert parent_for_upload.id == self.parent_id

    @pytest.mark.parametrize(
        "action,expected_success,expected_status",
        [
            (UploadAction.ERROR, False, EtlStatus.FAILED),
            (UploadAction.SKIP, True, EtlStatus.SKIPPED),
            (UploadAction.UPDATE, True, EtlStatus.PENDING),
        ],
        ids=["error-existing", "skip-existing", "update-existing"],
    )
    def test_existing_child_action_outcomes(
        self,
        action: UploadAction,
        expected_success: bool,
        expected_status: EtlStatus,
    ) -> None:
        """Verify expected behavior for existing child action outcomes."""
        child = self.create_child1_for_upload(ref1_id=self.ref1_id)
        cmd = self.create_command_for_parents(
            self.create_parent_for_upload(), on_exists=action
        )
        result = UploadResult(status=EtlStatus.PENDING)

        success = self.batch_uploader._apply_existing_child_action(cmd, child, result)

        assert success is expected_success
        assert result.status == expected_status

    @pytest.mark.parametrize(
        "action,child_id,expected_success,expected_status",
        [
            (UploadAction.ERROR, NULL_ID, False, EtlStatus.FAILED),
            (UploadAction.SKIP, NULL_ID, True, EtlStatus.SKIPPED),
            (UploadAction.CREATE, NULL_ID, True, EtlStatus.PENDING),
            (
                UploadAction.CREATE,
                UUID("aaaaaaaa-0000-0000-0000-000000000001"),
                True,
                EtlStatus.PENDING,
            ),
        ],
        ids=["error-new", "skip-new", "create-generated-id", "create-provided-id"],
    )
    def test_new_child_action_outcomes(
        self,
        action: UploadAction,
        child_id: UUID,
        expected_success: bool,
        expected_status: EtlStatus,
    ) -> None:
        """Verify expected behavior for new child action outcomes."""
        child = self.create_child1_for_upload(child_id=child_id, ref1_id=self.ref1_id)
        cmd = self.create_command_for_parents(
            self.create_parent_for_upload(), on_new=action
        )
        result = UploadResult(status=EtlStatus.PENDING)

        success = self.batch_uploader._apply_new_child_action(
            cmd, child, child_id, result
        )

        assert success is expected_success
        assert result.status == expected_status

    def test_existing_child_parent_link_mismatches_payload_and_storage(self) -> None:
        """Verify expected behavior for existing child parent link mismatches payload
        and storage."""
        child_id = self.random_ids[0]
        parent_id = self.random_ids[1]
        other_parent_id = self.random_ids[2]
        parent_for_upload = self.create_parent_for_upload(parent_id=parent_id)
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        child = self.create_child1_for_upload(
            child_id=child_id,
            parent_id=other_parent_id,
            ref1_id=self.ref1_id,
        )
        child_result = UploadResult(status=EtlStatus.PENDING)
        cmd = self.create_command_for_parents(parent_for_upload)

        success = self.batch_uploader._verify_child_parent_link(
            cmd,
            self.uow,
            self.user.id,
            parent_for_upload,
            parent_result,
            child,
            Child1,
            child_result,
            "child1_id",
            "parent_id",
            True,
            {child_id: other_parent_id},
            None,
        )

        assert not success
        assert child_result.has_log_code("13ba4246")
        assert child_result.has_log_code("cfc3da21")

    def test_prepare_child_for_creation_fails_without_resolved_parent_id(self) -> None:
        """Verify expected behavior for prepare child for creation fails without
        resolved parent id."""
        parent_for_upload = self.create_parent_for_upload()
        parent_result = FixtureParentUploadResult(status=EtlStatus.SKIPPED)
        child = self.create_child1_for_upload(ref1_id=self.ref1_id)
        child_result = UploadResult(status=EtlStatus.PENDING, is_new=True)
        create_pairs: list[tuple[Child1, UploadResult]] = []
        original_children: list[Child1ForUpload] = []

        self.batch_uploader._prepare_child_for_creation(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child,
            child_result,
            create_pairs,
            original_children,
        )

        assert child_result.status == EtlStatus.FAILED
        assert child_result.has_log_code("f701df83")
        assert not create_pairs

    def test_prepare_child_for_creation_accepts_persisted_child_instance(self) -> None:
        """Verify expected behavior for prepare child for creation accepts persisted
        child instance."""
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        child = Child1(
            child1_id=self.child1_id,
            parent_id=NULL_ID,
            ref1_id=self.ref1_id,
        )
        child_result = UploadResult(status=EtlStatus.PENDING, is_new=True)
        create_pairs: list[tuple[Child1, UploadResult]] = []
        original_children: list[Child1ForUpload] = []

        self.batch_uploader._prepare_child_for_creation(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child,
            child_result,
            create_pairs,
            original_children,
        )

        assert create_pairs == [(child, child_result)]
        assert child.parent_id == self.parent_id
        assert original_children == [child]

    def test_prepare_child_for_update_fails_without_resolved_parent_id(self) -> None:
        """Verify expected behavior for prepare child for update fails without
        resolved parent id."""
        parent_for_upload = self.create_parent_for_upload()
        parent_result = FixtureParentUploadResult(status=EtlStatus.SKIPPED)
        child = self.create_child1_for_upload(
            child_id=self.child1_id, ref1_id=self.ref1_id
        )
        child_result = UploadResult(status=EtlStatus.PENDING, is_new=False)
        update_pairs: list[tuple[Child1, UploadResult]] = []

        self.batch_uploader._prepare_child_for_update(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child,
            child_result,
            update_pairs,
        )

        assert child_result.status == EtlStatus.FAILED
        assert child_result.has_log_code("1417de99")
        assert not update_pairs

    def test_create_child_identifiers_skips_child_without_resolved_id(self) -> None:
        """Verify expected behavior for create child identifiers skips child without
        resolved id."""
        child = self.create_child2_for_upload(
            ref2_id=self.ref2_id,
            identifiers=[
                self.create_identifier_for_upload(
                    identifier_issuer_id=self.identifier_issuer_id
                )
            ],
        )
        parent_for_upload = self.create_parent_for_upload(children2=[child])
        cmd = self.create_command_for_parents(parent_for_upload)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)

        success = self.batch_uploader.create_child_identifiers(
            cmd, batch_result, self.uow
        )

        assert success
        self.service.app.handle.assert_not_called()

    def test_provided_link_id_with_unknown_code_fails(self) -> None:
        """Verify expected behavior for provided link id with unknown code fails."""
        child = self.create_child1_for_upload(
            ref1_id=self.ref1_id, ref1_code="unknown-code"
        )
        child_result = UploadResult(status=EtlStatus.PENDING)

        success = self.batch_uploader._verify_provided_link_id(
            child,
            child_result,
            self.ref1_id,
            "unknown-code",
            "ref1_id",
            "ref1_code",
            Ref1,
            "id",
            "code",
            {self.ref1_id: "known-code"},
            {"known-code": self.ref1_id},
        )

        assert not success
        assert child_result.has_log_code("95558de7")

    def test_empty_object_create_and_update_batches_are_successful_noops(self) -> None:
        """Verify expected behavior for empty object create and update batches are
        successful noops."""
        assert self.batch_uploader.create_objects(self.uow, self.user.id, Parent, [])
        assert self.batch_uploader.update_objects(self.uow, self.user.id, Parent, [])
        self.service.repository.crud.assert_not_called()

    def test_parent_identifier_verification_only_copies_id_when_parent_is_present(
        self,
    ) -> None:
        """Verify expected behavior for parent identifier verification only copies id
        when parent is present."""
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id
        ).model_copy(update={"parent": None})
        cmd = self.create_command_for_parents(parent_for_upload)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)

        assert self.batch_uploader.verify_parents_identifiers(
            cmd, batch_result, self.uow
        )

    def test_parent_identifier_verification_copies_resolved_id_to_parent(self) -> None:
        """Verify expected behavior for parent identifier verification copies
        resolved id to parent."""
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        cmd = self.create_command_for_parents(parent_for_upload)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)
        parent_for_upload.parent.parent_id = None

        assert self.batch_uploader.verify_parents_identifiers(
            cmd, batch_result, self.uow
        )
        assert parent_for_upload.parent.parent_id == self.parent_id

    def test_failed_parent_is_skipped_when_preparing_parent_ids(self) -> None:
        """Verify expected behavior for failed parent is skipped when preparing
        parent ids."""
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        cmd = self.create_command_for_parents(parent_for_upload)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)
        batch_result.parents[0].add_error("test-error", "already failed")

        parent_ids, has_parent_ids, success = self.batch_uploader._prepare_parent_ids(
            cmd, batch_result
        )

        assert parent_ids == [None]
        assert not has_parent_ids
        assert success

    def test_duplicate_parent_detection_ignores_missing_ids(self) -> None:
        """Verify expected behavior for duplicate parent detection ignores missing
        ids."""
        parents = [
            self.create_parent_for_upload(),
            self.create_parent_for_upload(parent_id=self.parent_id),
        ]
        cmd = self.create_command_for_parents(parents)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)
        parent_ids: list[UUID | None] = [None, self.parent_id]

        self.batch_uploader._mark_duplicate_parent_ids(cmd, batch_result, parent_ids)

        assert parent_ids == [None, self.parent_id]
        assert all(
            result.status == EtlStatus.PENDING for result in batch_result.parents
        )

    def test_update_parents_skips_upload_without_parent_model(self) -> None:
        """Verify expected behavior for update parents skips upload without parent
        model."""
        parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id
        ).model_copy(update={"parent": None})
        cmd = self.create_command_for_parents(parent_for_upload)
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)

        assert self.batch_uploader.update_parents(cmd, batch_result, self.uow)
        self.service.repository.crud.assert_not_called()

    def test_child_preparation_ignores_ineligible_results(self) -> None:
        """Verify expected behavior for child preparation ignores ineligible results."""
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        child = self.create_child1_for_upload(ref1_id=self.ref1_id)
        create_pairs: list[tuple[Child1, UploadResult]] = []
        create_originals: list[Child1ForUpload] = []

        self.batch_uploader._prepare_child_for_creation(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child,
            UploadResult(status=EtlStatus.PENDING, is_new=False),
            create_pairs,
            create_originals,
        )
        self.batch_uploader._prepare_child_for_update(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child,
            UploadResult(status=EtlStatus.PENDING, is_new=True),
            [],
        )

        assert not create_pairs
        assert not create_originals

    def test_child_preparation_skips_non_pending_and_passes_through_models(
        self,
    ) -> None:
        """Verify expected behavior for child preparation skips non pending and
        passes through models."""
        parent_for_upload = self.create_parent_for_upload(parent_id=self.parent_id)
        parent_result = FixtureParentUploadResult(status=EtlStatus.PENDING)
        child_for_upload = self.create_child1_for_upload(ref1_id=self.ref1_id)
        child_result = UploadResult(status=EtlStatus.SKIPPED, is_new=True)
        create_pairs: list[tuple[Child1, UploadResult]] = []
        create_originals: list[Child1ForUpload] = []

        self.batch_uploader._prepare_child_for_creation(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            child_for_upload,
            child_result,
            create_pairs,
            create_originals,
        )

        persisted_child = Child1(
            child1_id=self.child1_id,
            parent_id=NULL_ID,
            ref1_id=self.ref1_id,
        )
        update_pairs: list[tuple[Child1, UploadResult]] = []
        self.batch_uploader._prepare_child_for_update(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            persisted_child,
            UploadResult(status=EtlStatus.SKIPPED, is_new=False),
            [],
        )
        update_pairs: list[tuple[Child1, UploadResult]] = []
        self.batch_uploader._prepare_child_for_update(
            Child1,
            Child1ForUpload,
            "parent_id",
            parent_for_upload,
            parent_result,
            persisted_child,
            UploadResult(status=EtlStatus.PENDING, is_new=False),
            update_pairs,
        )

        assert not create_pairs
        assert not create_originals
        assert update_pairs[0][0] is persisted_child
        assert persisted_child.parent_id == self.parent_id

    def test_update_objects_does_not_treat_id_as_a_mutable_field(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify expected behavior for update objects does not treat id as a mutable
        field."""
        monkeypatch.setitem(
            self.batch_uploader.stored_model_field_props[Parent],
            "parent_id",
            ModelFieldProps(is_mutable_always=True),
        )
        submitted = Parent(parent_id=self.parent_id)
        existing = Parent(parent_id=self.parent_id)
        result = UploadResult(status=EtlStatus.PENDING)
        self.service.repository.crud.return_value = [existing]

        success = self.batch_uploader.update_objects(
            self.uow, self.user.id, Parent, [(submitted, result)]
        )

        assert success
        assert result.status == EtlStatus.SKIPPED
        assert self.service.repository.crud.call_count == 1

    def test_default_reference_data_verification_is_a_noop(self) -> None:
        """Verify expected behavior for default reference data verification is a
        noop."""
        cmd = self.create_command_for_parents(self.create_parent_for_upload())
        batch_result = ParentBatchUploadResult(batch_id=cmd.id, parents=[])
        default_uploader = BatchUploader(UploadParentsCommand, {}, self.service)

        assert default_uploader.verify_refdata(cmd, batch_result, self.uow)

    def test_create_objects_marks_only_duplicate_ids_after_repository_error(
        self,
    ) -> None:
        """Verify expected behavior for create objects marks only duplicate ids after
        repository error."""
        duplicate_id = self.random_ids[0]
        other_id = self.random_ids[1]
        duplicate_result = UploadResult(status=EtlStatus.PENDING)
        other_result = UploadResult(status=EtlStatus.PENDING)
        self.service.repository.crud.side_effect = DuplicateIdsError(
            "duplicate", "duplicate IDs", ids=[duplicate_id]
        )

        success = self.batch_uploader.create_objects(
            self.uow,
            self.user.id,
            Parent,
            [
                (Parent(parent_id=duplicate_id), duplicate_result),
                (Parent(parent_id=other_id), other_result),
            ],
        )

        assert not success
        assert duplicate_result.status == EtlStatus.FAILED
        assert duplicate_result.has_log_code("c9d0e1f2")
        assert other_result.status == EtlStatus.PENDING

    def test_create_objects_handles_duplicate_error_without_ids(self) -> None:
        """Verify expected behavior for create objects handles duplicate error
        without ids."""
        result = UploadResult(status=EtlStatus.PENDING)
        self.service.repository.crud.side_effect = DuplicateIdsError(
            "duplicate", "duplicate IDs"
        )

        success = self.batch_uploader.create_objects(
            self.uow,
            self.user.id,
            Parent,
            [(Parent(parent_id=self.parent_id), result)],
        )

        assert not success
        assert result.status == EtlStatus.PENDING

    def test_update_objects_rejects_null_id_without_repository_read(self) -> None:
        """Verify expected behavior for update objects rejects null id without
        repository read."""
        parent = Parent(parent_id=NULL_ID)
        result = UploadResult(status=EtlStatus.PENDING)

        success = self.batch_uploader.update_objects(
            self.uow, self.user.id, Parent, [(parent, result)]
        )

        assert not success
        assert result.status == EtlStatus.FAILED
        assert result.has_log_code("8b7824f4")
        self.service.repository.crud.assert_not_called()

    def test_objects_exist_preserves_null_positions_and_skips_all_null_ids(
        self,
    ) -> None:
        """Verify expected behavior for objects exist preserves null positions and
        skips all null ids."""
        all_null = self.batch_uploader.objects_exist(
            self.uow, self.user.id, Parent, [None, NULL_ID]
        )
        assert all_null == [False, False]
        self.service.repository.crud.return_value = [True]

        mixed = self.batch_uploader.objects_exist(
            self.uow, self.user.id, Parent, [None, self.parent_id]
        )

        assert mixed == [False, True]

    def test_obj_id_field_name_resolves_parent_child_wrappers_and_unknowns(
        self,
    ) -> None:
        """Verify expected behavior for obj id field name resolves parent child
        wrappers and unknowns."""
        parent_for_upload = self.create_parent_for_upload()
        child_for_upload = self.create_child1_for_upload(ref1_id=self.ref1_id)

        assert (
            self.batch_uploader._get_obj_id_field_name(parent_for_upload) == "parent_id"
        )
        assert (
            self.batch_uploader._get_obj_id_field_name(
                Child1(parent_id=self.parent_id, ref1_id=self.ref1_id)
            )
            == "child1_id"
        )
        assert (
            self.batch_uploader._get_obj_id_field_name(child_for_upload) == "child1_id"
        )
        ref_for_upload = self.create_ref1(self.ref1_id)
        with pytest.raises(KeyError, match="Could not determine ID field"):
            self.batch_uploader._get_obj_id_field_name(ref_for_upload)

    @pytest.mark.parametrize(
        "content,updates,expected,expected_updated",
        [
            ({"existing": "same"}, None, {"existing": "same"}, False),
            (
                {"existing": "same"},
                {"existing": "same"},
                {"existing": "same"},
                False,
            ),
            ({"existing": "same"}, {"existing": None}, {}, True),
            ({"existing": None}, {"existing": None}, {}, False),
        ],
        ids=["none-updates", "same-value", "remove-key", "remove-null-value"],
    )
    def test_update_sub_field_dict_noop_and_existing_key_removal(
        self,
        content: dict[str, str | None],
        updates: dict[str, str | None] | None,
        expected: dict[str, str | None],
        expected_updated: bool,
    ) -> None:
        """Verify expected behavior for update sub field dict noop and existing key
        removal."""
        is_updated = self.batch_uploader.update_sub_field_dict(content, updates)

        assert content == expected
        assert is_updated is expected_updated


@pytest.mark.parametrize(
    "parent_exists,on_exists,on_new,expected_status,info_code",
    [
        (
            True,
            UploadAction.SKIP,
            UploadAction.CREATE,
            EtlStatus.SKIPPED,
            "9f43d602",
        ),
        (
            False,
            UploadAction.UPDATE,
            UploadAction.CREATE,
            EtlStatus.PENDING,
            "3b9d87f4",
        ),
    ],
    ids=["existing-parent-skipped", "new-parent-created"],
)
class TestChildInferredParentVerification(BaseUploadTestCase):
    """Group tests for child inferred parent verification."""

    def test_parent_resolved_by_child_is_not_verified_twice(
        self,
        parent_exists: bool,
        on_exists: UploadAction,
        on_new: UploadAction,
        expected_status: EtlStatus,
        info_code: str,
    ) -> None:
        """Verify expected behavior for parent resolved by child is not verified
        twice."""
        parent_for_upload = self.create_parent_for_upload(
            children1=[
                self.create_child1_for_upload(
                    parent_id=self.random_ids[0],
                    ref1_id=self.ref1_id,
                )
            ]
        )
        cmd = self.create_command_for_parents(
            parent_for_upload,
            on_exists=on_exists,
            on_new=on_new,
        )
        batch_result = self.batch_uploader.init_batch_upload_result(cmd)
        parent_result = batch_result.parents[0]
        inferred_parent_id = self.random_ids[0]
        self.service.repository.crud.return_value = [parent_exists]
        self.service.repository.read_fields.return_value = [
            (self.ref1_id, "test_ref1_code")
        ]

        assert self.batch_uploader.verify_batch(cmd, batch_result, self.uow)

        assert parent_for_upload.id == inferred_parent_id
        assert parent_result.status == expected_status
        assert sum(log.code == info_code for log in parent_result.logs) == 1

        self.service.repository.crud.assert_called_once()
        assert sum(log.code == info_code for log in parent_result.logs) == 1


@pytest.mark.scenario_ids("TC-11-13-01")
class TestDuplicateIds(BaseUploadTestCase):
    """Duplicate-ID detection converts per-item hard failures into soft FAILED results."""

    def _make_child1(self, child_id: UUID) -> Child1ForUpload:
        """Construct a Child1ForUpload bypassing Pydantic validators (for dup-ID tests)."""
        return Child1ForUpload.model_construct(
            child1_id=child_id,
            parent_id=NULL_ID,
            ref1_id=self.ref1_id,
            ref1_code=None,
            a="a",
            b=[],
            c={},
        )

    def _make_parent(
        self,
        parent_id: UUID,
        children1: list[Child1ForUpload] | None = None,
    ) -> ParentForUpload:
        """Construct a ParentForUpload bypassing Pydantic validators."""
        return ParentForUpload.model_construct(
            id=parent_id,
            identifiers=None,
            children1=children1,
            children2=None,
            parent=Parent(a="a", b=[], c={}),
        )

    def _verify_only_cmd(self, parents: list[ParentForUpload]) -> UploadParentsCommand:
        """Build an UploadParentsCommand bypassing all Pydantic batch validators."""
        batch = ParentBatchForUpload.model_construct(
            id=uuid4(), batch_id=uuid4(), parents=parents
        )
        return UploadParentsCommand.model_construct(
            id=uuid4(),
            user=self.user,
            parent_batch=batch,
            on_exists=UploadAction.UPDATE,
            on_new=UploadAction.CREATE,
            verify_only=True,
        )

    def test_duplicate_parent_ids_both_failed_other_unaffected(self) -> None:
        """Duplicate parent UUID → both occurrences FAILED, distinct parent unaffected."""
        shared_id = UUID("aaaaaaaa-0000-0000-0000-000000000001")
        distinct_id = UUID("bbbbbbbb-0000-0000-0000-000000000002")
        p0 = self._make_parent(shared_id)
        p1 = self._make_parent(distinct_id)
        p2 = self._make_parent(shared_id)

        # objects_exist is called for the one distinct ID only.
        self.service.repository.crud.return_value = [False]

        batch_result = self.batch_uploader.upload_batch(  # type: ignore[assignment]
            self._verify_only_cmd([p0, p1, p2])
        )

        r0, r1, r2 = batch_result.get_parent_results()
        assert r0.status == EtlStatus.FAILED
        assert r0.has_log_code("a1b2c3d4")
        assert r2.status == EtlStatus.FAILED
        assert r2.has_log_code("a1b2c3d4")
        # Distinct parent: PENDING → SKIPPED by verify_only.
        assert r1.status == EtlStatus.SKIPPED

    def test_duplicate_child_within_one_parent_parent_failed(self) -> None:
        """Two children with the same UUID inside one parent → parent FAILED."""
        child_id = UUID("cccccccc-0000-0000-0000-000000000003")
        c0 = self._make_child1(child_id)
        c1 = self._make_child1(child_id)
        parent = self._make_parent(
            UUID("dddddddd-0000-0000-0000-000000000004"), children1=[c0, c1]
        )

        batch_result = self.batch_uploader.upload_batch(  # type: ignore[assignment]
            self._verify_only_cmd([parent])
        )

        (r,) = batch_result.get_parent_results()
        assert r.status == EtlStatus.FAILED
        assert r.has_log_code("e5f6a7b8")

    def test_duplicate_child_across_two_parents_both_parents_failed(self) -> None:
        """Same child UUID in two distinct parents → both parents FAILED, message names both."""
        parent_id_a = UUID("eeeeeeee-0000-0000-0000-000000000005")
        parent_id_b = UUID("ffffffff-0000-0000-0000-000000000006")
        child_id = UUID("11111111-1111-0000-0000-000000000007")
        pa = self._make_parent(
            parent_id_a,
            children1=[self._make_child1(child_id)],
        )
        pb = self._make_parent(
            parent_id_b,
            children1=[self._make_child1(child_id)],
        )

        # objects_exist for parents returns [True, True]; child objects_exist is bypassed.
        self.service.repository.crud.return_value = [True, True]

        batch_result = self.batch_uploader.upload_batch(  # type: ignore[assignment]
            self._verify_only_cmd([pa, pb])
        )

        ra, rb = batch_result.get_parent_results()
        assert ra.status == EtlStatus.FAILED
        assert ra.has_log_code("e5f6a7b8")
        assert rb.status == EtlStatus.FAILED
        assert rb.has_log_code("e5f6a7b8")
        error_msg = next(e.message for e in ra.logs if e.code == "e5f6a7b8")
        assert str(parent_id_a) in error_msg
        assert str(parent_id_b) in error_msg

    def test_non_duplicate_batch_unaffected(self) -> None:
        """Batch with fully distinct IDs produces no FAILED results and no duplicate codes."""
        id_a = UUID("22222222-0000-0000-0000-000000000001")
        id_b = UUID("33333333-0000-0000-0000-000000000002")
        c1a = UUID("44444444-0000-0000-0000-000000000003")
        c1b = UUID("55555555-0000-0000-0000-000000000004")
        pa = self._make_parent(id_a, children1=[self._make_child1(c1a)])
        pb = self._make_parent(id_b, children1=[self._make_child1(c1b)])

        # Both parents exist; child objects_exist is also called (two IDs each time).
        self.mock_crud_exists([True, True])
        # Both children reference self.ref1_id; resolve it so the batch is
        # genuinely clean, isolating this test to duplicate-ID detection only.
        self.service.repository.read_fields.return_value = [(self.ref1_id, "ref1_code")]

        batch_result = self.batch_uploader.upload_batch(  # type: ignore[assignment]
            self._verify_only_cmd([pa, pb])
        )

        ra, rb = batch_result.get_parent_results()
        for r in (ra, rb):
            assert r.status != EtlStatus.FAILED
            assert not r.has_log_code("a1b2c3d4")
            assert not r.has_log_code("e5f6a7b8")


class TestVerificationAttributionAndDryRun(BaseUploadTestCase):
    """
    LSP-3655: a child-level failure must be visible on its own parent's

    status (not just buried in a nested result), and a dry run (verify_only)
    must report the same outcome as a real run.
    """

    def _make_child_parent_id_mismatch_cmd(self) -> UploadParentsCommand:
        """Build a fresh command whose only problem is a child/parent ID mismatch."""
        child1_a = self.create_child1_for_upload(
            parent_id=self.random_ids[0],
            ref1_id=self.ref1_id,
            ref1_code=None,
        )
        child1_b = self.create_child1_for_upload(
            parent_id=self.random_ids[1],
            ref1_id=self.ref1_id,
            ref1_code=None,
        )
        parent_for_upload = self.create_parent_for_upload(
            parent_id=None,
            children1=[child1_a, child1_b],
        )
        return self.create_command_for_parents(parent_for_upload)

    def test_child_failure_propagates_to_parent_status(self) -> None:
        """A FAILED child result must also mark its own parent result FAILED."""
        self.service.repository.read_fields.return_value = [
            (self.ref1_id, "ref1_code"),
        ]
        self.mock_crud_exists([True])
        cmd = self._make_child_parent_id_mismatch_cmd().model_copy(
            update={"verify_only": True}
        )

        batch_result = self.upload_batch(cmd)

        parent_result = batch_result.parents[0]
        child_results = parent_result.children1 or []
        assert child_results[1].status == EtlStatus.FAILED
        assert child_results[1].has_log_code("13ba4246")
        assert parent_result.status == EtlStatus.FAILED
        assert parent_result.has_log_code("6a1f3d0c")

    def test_dry_run_and_real_run_report_same_failure(self) -> None:
        """verify_only=True and verify_only=False must agree on batch outcome."""
        self.service.repository.read_fields.return_value = [
            (self.ref1_id, "ref1_code"),
        ]
        self.mock_crud_exists([True])

        dry_run_cmd = self._make_child_parent_id_mismatch_cmd().model_copy(
            update={"verify_only": True}
        )
        real_run_cmd = self._make_child_parent_id_mismatch_cmd().model_copy(
            update={"verify_only": False}
        )

        dry_run_result = self.upload_batch(dry_run_cmd)
        real_run_result = self.upload_batch(real_run_cmd)

        for result in (dry_run_result, real_run_result):
            self.expectBatchFailed(result)
            assert result.parents[0].status == EtlStatus.FAILED
            assert result.has_log_code("02095f22")

    def test_resolve_status_reports_failed_when_any_descendant_failed(self) -> None:
        """A mix of FAILED and successful descendants must resolve to FAILED, not PROCESSED."""
        ok_parent = FixtureParentUploadResult(status=EtlStatus.CREATED)
        bad_parent = FixtureParentUploadResult(status=EtlStatus.PENDING)
        bad_parent.add_error("test_code_dead_beef", "boom")
        batch_result = ParentBatchUploadResult(
            batch_id=uuid4(),
            status=EtlStatus.PENDING,
            parents=[ok_parent, bad_parent],
        )

        batch_result.resolve_status()

        assert batch_result.status == EtlStatus.FAILED
        assert batch_result.has_log_code("1f8d4c65")


class _RecordingCrud:
    """Stand-in for repository.crud that answers existence and reads, and records creates.

    Created objects are recorded per model class so a test can check exactly which
    objects were written.
    """

    def __init__(self, existing: list[Model] | None = None) -> None:
        self.existing = existing or []
        self.created: dict[type[Model], list[Any]] = {}

    def __call__(
        self,
        uow: BaseUnitOfWork,
        user_id: UUID | None,
        model_class: type[Model],
        operation: CrudOperation,
        **kwargs: Any,
    ) -> list[Any]:
        id_field_name = model_class.ENTITY.get_id_field_name()
        existing_by_id = {
            getattr(x, id_field_name): x
            for x in self.existing
            if isinstance(x, model_class)
        }
        if operation == CrudOperation.EXISTS_SOME:
            return [x in existing_by_id for x in kwargs["obj_ids"]]
        if operation == CrudOperation.READ_SOME:
            return [existing_by_id[x] for x in kwargs["obj_ids"]]
        if operation == CrudOperation.CREATE_SOME:
            self.created.setdefault(model_class, []).extend(kwargs["objs"])
            return [getattr(x, id_field_name) for x in kwargs["objs"]]
        raise AssertionError(f"Unexpected crud operation {operation} on {model_class}")


class TestOneBadItemFailsOnItsOwn(BaseUploadTestCase):
    """A parent that fails verification can be left out on its own.

    With fail_batch_on_item_error=False the other parents in the batch are stored.
    With the default, one bad parent still stops the whole batch.
    """

    GOOD_REF1_CODE = "existing_code"
    BAD_REF1_CODE = "non_existent_code"

    def setup_method(self) -> None:
        """Answer Ref1 lookups with one existing Ref1 and record repository writes."""
        super().setup_method()
        existing_ref1 = self.create_ref1(self.ref1_id, self.GOOD_REF1_CODE)
        self.service.repository.read_fields.return_value = [
            (existing_ref1.id, existing_ref1.code)
        ]
        self.crud = _RecordingCrud()
        self.service.repository.crud.side_effect = self.crud

    def _child1(self, ref1_code: str, a: str) -> Child1ForUpload:
        return self.create_child1_for_upload(ref1_id=NULL_ID, ref1_code=ref1_code, a=a)

    def _cmd(
        self,
        parents: list[ParentForUpload],
        fail_batch_on_item_error: bool = False,
        verify_only: bool = False,
        on_exists: UploadAction = UploadAction.UPDATE,
    ) -> UploadParentsCommand:
        return self.create_command_for_parents(parents, on_exists=on_exists).model_copy(
            update={
                "fail_batch_on_item_error": fail_batch_on_item_error,
                "verify_only": verify_only,
            }
        )

    def _good_bad_good_parents(self) -> list[ParentForUpload]:
        """Three new parents; the middle one has one bad and one good child."""
        return [
            self.create_parent_for_upload(
                a="good0", children1=[self._child1(self.GOOD_REF1_CODE, "c0")]
            ),
            self.create_parent_for_upload(
                a="bad1",
                children1=[
                    self._child1(self.BAD_REF1_CODE, "c1_bad"),
                    self._child1(self.GOOD_REF1_CODE, "c1_good"),
                ],
            ),
            self.create_parent_for_upload(
                a="good2", children1=[self._child1(self.GOOD_REF1_CODE, "c2")]
            ),
        ]

    def test_good_parents_are_stored_when_one_fails_verification(self) -> None:
        """Only the two good parents and their children are created."""
        batch_result = self.upload_batch(self._cmd(self._good_bad_good_parents()))

        assert [x.a for x in self.crud.created[Parent]] == ["good0", "good2"]
        assert [x.a for x in self.crud.created[Child1]] == ["c0", "c2"]
        good0, bad1, good2 = batch_result.parents
        for parent_result in (good0, good2):
            assert parent_result.status == EtlStatus.CREATED
            assert parent_result.children1[0].status == EtlStatus.CREATED  # type: ignore[index]
        assert bad1.status == EtlStatus.FAILED
        assert [x.status for x in bad1.children1 or []] == [
            EtlStatus.FAILED,
            EtlStatus.SKIPPED,
        ]
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "c0f70912")
        assert not batch_result.has_log_code("02095f22")

    def test_existing_parent_with_one_bad_child_gets_no_children_written(self) -> None:
        """The good child of an existing parent that failed is not created either."""
        existing_parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id,
            children1=[
                self._child1(self.BAD_REF1_CODE, "existing_bad"),
                self._child1(self.GOOD_REF1_CODE, "existing_good"),
            ],
        )
        self.crud.existing = [
            self.get_parent_from_for_upload(existing_parent_for_upload).model_copy(
                update={"parent_id": self.parent_id}
            )
        ]
        new_parent_for_upload = self.create_parent_for_upload(
            a="new", children1=[self._child1(self.GOOD_REF1_CODE, "new_good")]
        )

        batch_result = self.upload_batch(
            self._cmd([existing_parent_for_upload, new_parent_for_upload])
        )

        assert [x.a for x in self.crud.created[Parent]] == ["new"]
        assert [x.a for x in self.crud.created[Child1]] == ["new_good"]
        assert batch_result.parents[0].status == EtlStatus.FAILED
        assert batch_result.parents[1].status == EtlStatus.CREATED

    def test_nothing_is_stored_when_every_parent_fails(self) -> None:
        """With no parent left to store, the batch fails as before."""
        parents = [
            self.create_parent_for_upload(
                a=f"bad{i}", children1=[self._child1(self.BAD_REF1_CODE, f"c{i}")]
            )
            for i in range(2)
        ]

        batch_result = self.upload_batch(self._cmd(parents))

        assert not self.crud.created
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "02095f22")

    def test_nothing_is_stored_when_no_parent_can_be_blamed(self) -> None:
        """A verification error that no parent carries stops the whole batch."""
        self.batch_uploader.verify_batch = Mock(return_value=False)  # type: ignore[method-assign]

        batch_result = self.upload_batch(self._cmd(self._good_bad_good_parents()))

        assert not self.crud.created
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "02095f22")

    def _verify_batch_with_batch_level_error(
        self,
        cmd: command_module.UploadBatchCommandMixin,
        batch_result: BaseBatchUploadResult,
        uow: BaseUnitOfWork,
    ) -> bool:
        """Verify as usual, then add an error that belongs to the batch, not a parent."""
        self.original_verify_batch(cmd, batch_result, uow)
        batch_result.add_error("7eeced9e", "Missing new alleles: ...")
        return False

    def test_nothing_is_stored_when_the_batch_itself_has_an_error(self) -> None:
        """A batch-level error stops the batch, even when a parent also failed."""
        self.original_verify_batch = self.batch_uploader.verify_batch
        self.batch_uploader.verify_batch = self._verify_batch_with_batch_level_error  # type: ignore[method-assign]

        batch_result = self.upload_batch(self._cmd(self._good_bad_good_parents()))

        assert not self.crud.created
        assert batch_result.parents[1].status == EtlStatus.FAILED
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "02095f22")
        assert not batch_result.has_log_code("c0f70912")

    def test_children_of_a_skipped_parent_are_stored_when_another_fails(self) -> None:
        """A parent left alone by on_exists=SKIP still has its new children stored."""
        existing_parent_for_upload = self.create_parent_for_upload(
            parent_id=self.parent_id,
            children1=[self._child1(self.GOOD_REF1_CODE, "existing_good")],
        )
        self.crud.existing = [
            self.get_parent_from_for_upload(existing_parent_for_upload).model_copy(
                update={"parent_id": self.parent_id}
            )
        ]
        bad_parent_for_upload = self.create_parent_for_upload(
            a="bad", children1=[self._child1(self.BAD_REF1_CODE, "new_bad")]
        )

        batch_result = self.upload_batch(
            self._cmd(
                [existing_parent_for_upload, bad_parent_for_upload],
                on_exists=UploadAction.SKIP,
            )
        )

        assert Parent not in self.crud.created
        assert [x.a for x in self.crud.created[Child1]] == ["existing_good"]
        assert batch_result.parents[0].status == EtlStatus.SKIPPED
        assert batch_result.parents[0].children1[0].status == EtlStatus.CREATED  # type: ignore[index]
        assert batch_result.parents[1].status == EtlStatus.FAILED
        self.expectHasLogCode(batch_result, "c0f70912")
        assert not batch_result.has_log_code("02095f22")

    def test_default_still_stores_nothing(self) -> None:
        """fail_batch_on_item_error defaults to True: one bad parent stops the batch."""
        cmd = self.create_command_for_parents(self._good_bad_good_parents())
        assert cmd.fail_batch_on_item_error is True

        batch_result = self.upload_batch(cmd)

        assert not self.crud.created
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "02095f22")
        assert not batch_result.has_log_code("c0f70912")

    def test_dry_run_reports_like_a_real_run(self) -> None:
        """verify_only stores nothing, but reports the same parent outcome and code."""
        batch_result = self.upload_batch(
            self._cmd(self._good_bad_good_parents(), verify_only=True)
        )

        assert not self.crud.created
        assert [x.status for x in batch_result.parents] == [
            EtlStatus.SKIPPED,
            EtlStatus.FAILED,
            EtlStatus.SKIPPED,
        ]
        self.expectBatchFailed(batch_result)
        self.expectHasLogCode(batch_result, "c0f70912")


class TestChildOrderCreateOrdering(BaseUploadTestCase):
    """Children linked by foreign keys are created in dependency order."""

    def test_children_are_created_in_child_order(self) -> None:
        """Verify expected behavior for children are created in child order."""
        existing_ref1 = self.create_ref1(self.ref1_id, "test_ref1_code")
        existing_ref2 = self.create_ref2(self.ref2_id, "test_ref2_code")
        child1_for_upload = self.create_child1_for_upload(ref1_code=existing_ref1.code)
        child2_for_upload = self.create_child2_for_upload(ref2_code=existing_ref2.code)
        parent_for_upload = self.create_parent_for_upload(
            children1=[child1_for_upload], children2=[child2_for_upload]
        )

        created_parent_id = self.random_ids[0]
        created_child1_id = self.random_ids[1]
        created_child2_id = self.random_ids[2]
        self.service.generate_id.side_effect = [
            created_parent_id,
            created_child1_id,
            created_child2_id,
        ]
        self.service.repository.crud.side_effect = [
            [created_parent_id],
            [created_child1_id],
            [created_child2_id],
        ]
        self.service.repository.read_fields.side_effect = [
            [(existing_ref1.id, existing_ref1.code)],
        ]
        self.service.app.handle.side_effect = [[existing_ref2]]

        batch_result = self.upload_batch(parent_for_upload)
        self.expectBatchProcessed(batch_result)

        created_model_classes = [
            call.args[2]
            for call in self.service.repository.crud.call_args_list
            if len(call.args) > 3 and call.args[3] == CrudOperation.CREATE_SOME
        ]
        assert created_model_classes.index(Child1) < created_model_classes.index(Child2)


class TestUnchangeableFieldsInVerification(BaseUploadTestCase):
    """LSP-4178: a changed immutable field fails its item during verification."""

    def _bad_and_good_parent(
        self,
    ) -> tuple[ParentForUpload, ParentForUpload, Parent, Parent]:
        """An existing parent that changes an immutable field, and a good one."""
        bad = self.create_parent_for_upload(parent_id=self.random_ids[0], x="new")
        good = self.create_parent_for_upload(parent_id=self.random_ids[1], a="new_a")
        existing_bad = self.get_parent_from_for_upload(bad, x="existing")
        existing_good = self.get_parent_from_for_upload(good, a="old_a")
        return bad, good, existing_bad, existing_good

    def _upload(
        self, parents: list[ParentForUpload], **cmd_updates: Any
    ) -> ParentBatchUploadResult:
        cmd = self.create_command_for_parents(parents).model_copy(update=cmd_updates)
        return self.upload_batch(cmd)

    def test_other_parent_is_stored_when_flag_is_false(self) -> None:
        """Verify expected behavior for other parent is stored when flag is false."""
        bad, good, existing_bad, existing_good = self._bad_and_good_parent()
        self.service.repository.crud.side_effect = [
            [True, True],  # Parents exist
            [existing_bad, existing_good],  # Stored parents, read in verification
            [existing_good.parent_id],  # Updated parent IDs
        ]
        batch_result = self._upload([bad, good], fail_batch_on_item_error=False)

        assert batch_result.parents[0].status == EtlStatus.FAILED
        assert batch_result.parents[0].has_log_code("f5e09001")
        assert batch_result.parents[1].status == EtlStatus.UPDATED
        assert batch_result.has_log_code("c0f70912")
        assert not batch_result.has_log_code("05358e8a")
        assert existing_good.a == "new_a"
        self.uow.rollback.assert_not_called()

    def test_nothing_is_stored_with_default_flag(self) -> None:
        """Verify expected behavior for nothing is stored with default flag."""
        bad, good, existing_bad, existing_good = self._bad_and_good_parent()
        self.service.repository.crud.side_effect = [
            [True, True],
            [existing_bad, existing_good],
        ]
        batch_result = self._upload([bad, good])

        assert batch_result.parents[0].has_log_code("f5e09001")
        assert batch_result.has_log_code("02095f22")
        assert not batch_result.has_log_code("05358e8a")
        assert existing_good.a == "old_a"  # Not updated
        assert self.service.repository.crud.call_count == 2  # No UPDATE_SOME

    def test_verify_only_reports_the_error(self) -> None:
        """Verify expected behavior for verify only reports the error."""
        bad, good, existing_bad, existing_good = self._bad_and_good_parent()
        self.service.repository.crud.side_effect = [
            [True, True],
            [existing_bad, existing_good],
        ]
        batch_result = self._upload([bad, good], verify_only=True)

        assert batch_result.parents[0].has_log_code("f5e09001")
        assert batch_result.has_log_code("02095f22")

    def test_update_objects_uses_objects_read_in_verification(self) -> None:
        """update_objects does not read again, but still checks as a safeguard."""
        bad, _, existing_bad, _ = self._bad_and_good_parent()
        parent = bad.get_parent()
        assert parent is not None
        result = ParentUploadResult()
        parent.parent_id = self.random_ids[0]  # type: ignore[attr-defined]
        self.batch_uploader._stored_objs = {Parent: {self.random_ids[0]: existing_bad}}

        success = self.batch_uploader.update_objects(
            self.uow, None, Parent, [(parent, result)]
        )

        assert not success
        assert result.has_log_code("f5e09001")
        self.service.repository.crud.assert_not_called()

    def test_child_changing_immutable_field_fails_its_parent(self) -> None:
        """Verify expected behavior for child changing immutable field fails its
        parent."""
        child_id = self.random_ids[2]
        child = self.create_child1_for_upload(
            child_id=child_id,
            parent_id=self.random_ids[0],
            ref1_id=self.ref1_id,
            x="new",
        )
        bad = self.create_parent_for_upload(
            parent_id=self.random_ids[0], children1=[child]
        )
        good = self.create_parent_for_upload(parent_id=self.random_ids[1], a="new_a")
        existing_bad = self.get_parent_from_for_upload(bad)
        existing_good = self.get_parent_from_for_upload(good, a="old_a")
        existing_child = Child1(
            child1_id=child_id,
            parent_id=self.random_ids[0],
            ref1_id=self.ref1_id,
            a="test_a",
            b=[],
            c={},
            x="existing",
            y=None,
            z=None,
        )
        self.service.repository.read_fields.side_effect = [
            [(child_id, self.random_ids[0])],  # Child exists
            [(self.ref1_id, "ref1_code")],
        ]
        self.service.repository.crud.side_effect = [
            [True, True],  # Parents exist
            [existing_bad, existing_good],  # Stored parents (bad one is unchanged)
            [existing_child],  # Stored child
            [existing_good.parent_id],  # Updated parent IDs
        ]
        batch_result = self._upload([bad, good], fail_batch_on_item_error=False)

        assert batch_result.parents[0].status == EtlStatus.FAILED
        assert (batch_result.parents[0].children1 or [])[0].has_log_code("f5e09001")
        assert batch_result.parents[1].status == EtlStatus.UPDATED
        assert batch_result.has_log_code("c0f70912")


@pytest.mark.scenario_ids("TC-SEC-30-03")
class TestPendingLinkObjs(BaseUploadTestCase):
    """Links to pending objects, provided by the batch itself, resolve like stored ones."""

    def _get_maps(
        self, ids: set[UUID], codes: set[str], is_same_service: bool = True
    ) -> tuple[dict[UUID, str], dict[str, UUID]]:
        return self.batch_uploader._get_link_id_code_maps(
            self.uow,
            self.user,
            Ref1,
            "id",
            "code",
            ids,
            codes,
            is_same_service,
        )

    def test_pending_obj_resolves_by_id(self) -> None:
        """Verify expected behavior for pending obj resolves by id."""
        stored = self.create_ref1(self.ref1_id, "stored_code")
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref1: [pending]}
        self.service.repository.read_fields.return_value = [(stored.id, stored.code)]

        id_code_map, code_id_map = self._get_maps({stored.id, pending.id}, set())  # type: ignore[arg-type]

        assert id_code_map == {stored.id: "stored_code", pending.id: "pending_code"}
        assert code_id_map == {"stored_code": stored.id, "pending_code": pending.id}

    def test_pending_obj_resolves_by_code(self) -> None:
        """Verify expected behavior for pending obj resolves by code."""
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref1: [pending]}
        self.service.repository.read_fields.return_value = []

        id_code_map, code_id_map = self._get_maps(set(), {"pending_code"})

        assert id_code_map == {pending.id: "pending_code"}
        assert code_id_map == {"pending_code": pending.id}

    def test_pending_obj_resolves_without_same_service(self) -> None:
        """Verify expected behavior for pending obj resolves without same service."""
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref1: [pending]}
        self.service.app = Mock()
        self.service.app.handle.return_value = []

        id_code_map, code_id_map = self._get_maps(
            set(), {"pending_code"}, is_same_service=False
        )

        assert id_code_map == {pending.id: "pending_code"}
        assert code_id_map == {"pending_code": pending.id}

    def test_pending_obj_not_asked_for_is_left_out(self) -> None:
        """Verify expected behavior for pending obj not asked for is left out."""
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref1: [pending]}
        self.service.repository.read_fields.return_value = []

        assert self._get_maps({self.ref1_id}, {"other_code"}) == ({}, {})

    def test_pending_obj_of_other_model_is_left_out(self) -> None:
        """Verify expected behavior for pending obj of other model is left out."""
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref2: [pending]}
        self.service.repository.read_fields.return_value = []

        assert self._get_maps({self.ref2_id}, {"pending_code"}) == ({}, {})

    def test_without_pending_objs_only_stored_resolve(self) -> None:
        """Verify expected behavior for without pending objs only stored resolve."""
        stored = self.create_ref1(self.ref1_id, "stored_code")
        self.service.repository.read_fields.return_value = [(stored.id, stored.code)]

        assert self._get_maps({stored.id}, set()) == (  # type: ignore[arg-type]
            {stored.id: "stored_code"},
            {"stored_code": stored.id},
        )

    def test_no_lookup_without_ids_and_codes(self) -> None:
        """Verify expected behavior for no lookup without ids and codes."""
        self.batch_uploader.pending_link_objs = {
            Ref1: [self.create_ref1(self.ref2_id, "pending_code")]
        }

        assert self._get_maps(set(), set()) == ({}, {})
        self.service.repository.read_fields.assert_not_called()

    def test_upload_batch_starts_without_pending_objs(self) -> None:
        """Verify expected behavior for upload batch starts without pending objs."""
        pending = self.create_ref1(self.ref2_id, "pending_code")
        self.batch_uploader.pending_link_objs = {Ref1: [pending]}
        child1_for_upload = self.create_child1_for_upload(
            ref1_id=NULL_ID, ref1_code="pending_code"
        )
        parent_for_upload = self.create_parent_for_upload(children1=[child1_for_upload])
        self.service.repository.read_fields.side_effect = [[]]

        batch_result = self.upload_batch(parent_for_upload)

        self.expectBatchFailed(batch_result)
        assert self.batch_uploader.pending_link_objs == {}

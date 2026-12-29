"""Check upload result identifiers and model fields."""

from datetime import UTC, datetime
from typing import Any, ClassVar, get_args
from uuid import UUID, uuid4

import pytest

from gen_epix.casedb.domain.model import CaseUploadResult
from gen_epix.commondb.domain.enum import DataIssueType
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.organization import IdentifierForUpload
from gen_epix.commondb.domain.model.upload import (
    BaseBatchUploadResult,
    DataIssue,
    IdentifiersMixin,
    ParentForUpload,
    ParentUploadResult,
    UploadResult,
    UploadResultWithIdentifiers,
)
from gen_epix.etl.enum import EtlStatus
from gen_epix.etl.model import Result
from gen_epix.fastapp.domain import Entity, create_links
from gen_epix.omopdb.domain.model import PersonUploadResult
from gen_epix.seqdb.domain.model import SampleUploadResult
from test.commondb.unit.upload.model import (
    Child1,
    Child1ForUpload,
    Child2,
    Child2ForUpload,
    Parent,
    ParentBatchForUpload,
    ParentBatchUploadResult,
)
from test.commondb.unit.upload.model import ParentForUpload as FixtureParentForUpload
from test.commondb.unit.upload.model import (
    ParentUploadResult as FixtureParentUploadResult,
)


@pytest.mark.parametrize(
    ("result_class", "expected_result_id"),
    [
        (UploadResult, "c4f1a9e2"),
        (UploadResultWithIdentifiers, "06e14d51"),
        (ParentUploadResult, "f354e913"),
        (BaseBatchUploadResult, "6d64fbc3"),
    ],
    ids=["upload", "with-identifiers", "parent", "batch"],
)
def test_result_id_is_registered_and_object_id_remains_a_field(
    result_class: type[Result], expected_result_id: str
) -> None:
    """Verify expected behavior for result id is registered and object id remains a
    field."""
    assert result_class.RESULT_ID == expected_result_id
    assert Result._SUBCLASS_REGISTRY[expected_result_id] is result_class
    assert "id" in result_class.model_fields
    assert "RESULT_ID" not in result_class.model_fields


def make_parent(
    parent_id: UUID | None = None,
    identifiers: list[IdentifierForUpload] | None = None,
    children1: list[Child1ForUpload] | None = None,
    children2: list[Child2ForUpload] | None = None,
) -> FixtureParentForUpload:
    """Build parent."""
    return FixtureParentForUpload(
        id=parent_id,
        identifiers=identifiers,
        children1=children1,
        children2=children2,
        parent=Parent(a="a"),
    )


def make_batch(parents: list[FixtureParentForUpload]) -> ParentBatchForUpload:
    """Build batch."""
    return ParentBatchForUpload(parents=parents)


def make_child1(
    child_id: UUID | None = None, parent_id: UUID = NULL_ID
) -> Child1ForUpload:
    """Build child1."""
    return Child1ForUpload(child1_id=child_id, parent_id=parent_id, ref1_code="ref1")


def make_child2(
    child_id: UUID | None = None,
    parent_id: UUID = NULL_ID,
    child1_id: UUID | None = None,
    identifiers: list[IdentifierForUpload] | None = None,
) -> Child2ForUpload:
    """Build child2."""
    return Child2ForUpload(
        child2_id=child_id,
        parent_id=parent_id,
        ref2_id=NULL_ID,
        child1_id=child1_id,
        identifiers=identifiers,
    )


def make_data_issue(issue_type: DataIssueType, code: str) -> DataIssue:
    """Build data issue."""
    return DataIssue(
        original_value="original",
        updated_value=None,
        data_issue_type=issue_type,
        code=code,
        message="issue",
    )


class TestIdentifierValidation:
    """Group tests for identifier validation."""

    def test_none_and_single_identifier_are_valid(self) -> None:
        """Verify expected behavior for none and single identifier are valid."""
        assert make_child2().identifiers is None
        identifier = IdentifierForUpload(
            identifier_issuer_code="issuer", external_id="one"
        )
        assert make_child2(identifiers=[identifier]).identifiers == [identifier]

    def test_duplicate_issuer_id_is_rejected(self) -> None:
        """Verify expected behavior for duplicate issuer id is rejected."""
        issuer_id = uuid4()
        identifiers = [
            IdentifierForUpload(
                identifier_issuer_id=issuer_id,
                identifier_issuer_code="issuer-a",
                external_id="one",
            ),
            IdentifierForUpload(
                identifier_issuer_id=issuer_id,
                identifier_issuer_code="issuer-b",
                external_id="two",
            ),
        ]

        with pytest.raises(ValueError, match="Duplicate identifier issuer ID"):
            make_child2(identifiers=identifiers)

    def test_duplicate_issuer_code_without_ids_is_rejected(self) -> None:
        """Verify expected behavior for duplicate issuer code without ids is
        rejected."""
        identifiers = [
            IdentifierForUpload(identifier_issuer_code="issuer", external_id="one"),
            IdentifierForUpload(identifier_issuer_code="issuer", external_id="two"),
        ]

        with pytest.raises(ValueError, match="Duplicate identifier issuer code"):
            make_child2(identifiers=identifiers)

    def test_issuer_code_cannot_map_to_different_ids(self) -> None:
        """Verify expected behavior for issuer code cannot map to different ids."""
        identifiers = [
            IdentifierForUpload(
                identifier_issuer_id=uuid4(),
                identifier_issuer_code="issuer",
                external_id="one",
            ),
            IdentifierForUpload(
                identifier_issuer_id=uuid4(),
                identifier_issuer_code="issuer",
                external_id="two",
            ),
        ]

        with pytest.raises(ValueError, match="Inconsistent identifier issuer ID"):
            make_child2(identifiers=identifiers)


class TestSubset:
    """Group tests for subset."""

    def test_keeps_whole_parents_matching_predicate(self) -> None:
        """Verify expected behavior for keeps whole parents matching predicate."""
        parent1 = make_parent()
        parent2 = make_parent()
        batch = make_batch([parent1, parent2])

        result = batch.subset(lambda parent: parent is parent1)

        assert result.parents == [parent1]

    def test_preserves_order(self) -> None:
        """Verify expected behavior for preserves order."""
        parent1, parent2, parent3 = make_parent(), make_parent(), make_parent()
        batch = make_batch([parent1, parent2, parent3])

        result = batch.subset(lambda parent: parent is not parent2)

        assert result.parents == [parent1, parent3]

    def test_subset_to_zero(self) -> None:
        """Verify expected behavior for subset to zero."""
        batch = make_batch([make_parent(), make_parent()])

        result = batch.subset(lambda parent: False)

        assert result.parents == []

    def test_by_index_selects_and_preserves_given_order(self) -> None:
        """Verify expected behavior for by index selects and preserves given order."""
        parent1, parent2, parent3 = make_parent(), make_parent(), make_parent()
        batch = make_batch([parent1, parent2, parent3])

        result = batch.subset_by_index([2, 0])

        assert result.parents == [parent3, parent1]

    def test_default_id_and_created_at_are_fresh(self) -> None:
        """Verify expected behavior for default id and created at are fresh."""
        batch = make_batch([make_parent()])

        result = batch.subset(lambda parent: True)

        assert result.id != batch.id
        assert result.created_at != batch.created_at

    def test_explicit_id_and_created_at_are_used(self) -> None:
        """Verify expected behavior for explicit id and created at are used."""
        batch = make_batch([make_parent()])
        new_id = uuid4()
        new_created_at = datetime(2020, 1, 1, tzinfo=UTC)

        result = batch.subset(lambda parent: True, id=new_id, created_at=new_created_at)

        assert result.id == new_id
        assert result.created_at == new_created_at


class TestMerge:
    """Group tests for merge."""

    def test_concatenates_parents_in_order(self) -> None:
        """Verify expected behavior for concatenates parents in order."""
        parent1, parent2, parent3 = make_parent(), make_parent(), make_parent()
        batch_a = make_batch([parent1, parent2])
        batch_b = make_batch([parent3])

        result = ParentBatchForUpload.merge([batch_a, batch_b])

        assert result.parents == [parent1, parent2, parent3]

    def test_empty_sequence_raises(self) -> None:
        """Verify expected behavior for empty sequence raises."""
        with pytest.raises(ValueError, match="empty"):
            ParentBatchForUpload.merge([])

    def test_foreign_class_raises(self) -> None:
        """Verify expected behavior for foreign class raises."""

        class OtherBatch(ParentBatchForUpload):
            """Support tests involving other batch."""

        batch_a = make_batch([make_parent()])
        batch_b = OtherBatch(parents=[make_parent()])

        with pytest.raises(ValueError, match="type"):
            ParentBatchForUpload.merge([batch_a, batch_b])

    def test_duplicate_parent_id_raises(self) -> None:
        """Verify expected behavior for duplicate parent id raises."""
        shared_id = uuid4()
        batch_a = make_batch([make_parent(parent_id=shared_id)])
        batch_b = make_batch([make_parent(parent_id=shared_id)])

        with pytest.raises(ValueError, match="Duplicate parent IDs"):
            ParentBatchForUpload.merge([batch_a, batch_b])

    def test_duplicate_identifier_raises(self) -> None:
        """Verify expected behavior for duplicate identifier raises."""
        identifier = IdentifierForUpload(
            identifier_issuer_id=uuid4(), external_id="shared"
        )
        batch_a = make_batch([make_parent(identifiers=[identifier])])
        batch_b = make_batch([make_parent(identifiers=[identifier])])

        with pytest.raises(ValueError, match="Duplicate parent identifiers"):
            ParentBatchForUpload.merge([batch_a, batch_b])

    def test_cross_parent_intra_parent_link_raises(self) -> None:
        """Verify expected behavior for cross parent intra parent link raises."""
        shared_child1_id = uuid4()
        parent1 = make_parent(
            children1=[Child1ForUpload(child1_id=shared_child1_id, ref1_code="r1")]
        )
        parent2 = make_parent(
            children2=[Child2ForUpload(child1_id=shared_child1_id, ref2_id=NULL_ID)]
        )
        batch_a = make_batch([parent1])
        batch_b = make_batch([parent2])

        with pytest.raises(ValueError, match="Inconsistent intra-parent link"):
            ParentBatchForUpload.merge([batch_a, batch_b])

    def test_default_id_and_created_at_are_fresh(self) -> None:
        """Verify expected behavior for default id and created at are fresh."""
        batch_a = make_batch([make_parent()])
        batch_b = make_batch([make_parent()])

        result = ParentBatchForUpload.merge([batch_a, batch_b])

        assert result.id not in (batch_a.id, batch_b.id)

    def test_explicit_id_and_created_at_are_used(self) -> None:
        """Verify expected behavior for explicit id and created at are used."""
        batch_a = make_batch([make_parent()])
        batch_b = make_batch([make_parent()])
        new_id = uuid4()
        new_created_at = datetime(2020, 1, 1, tzinfo=UTC)

        result = ParentBatchForUpload.merge(
            [batch_a, batch_b], id=new_id, created_at=new_created_at
        )

        assert result.id == new_id
        assert result.created_at == new_created_at


class TestParentForUploadValidation:
    """Group tests for parent for upload validation."""

    def test_parent_id_is_synchronized_in_both_directions(self) -> None:
        """Verify expected behavior for parent id is synchronized in both directions."""
        parent_id = uuid4()
        from_upload_id = FixtureParentForUpload(id=parent_id, parent=Parent(a="a"))
        from_parent_id = FixtureParentForUpload(
            parent=Parent(parent_id=parent_id, a="a")
        )

        assert from_upload_id.parent is not None
        assert from_upload_id.parent.parent_id == parent_id
        assert from_parent_id.id == parent_id

    def test_null_parent_id_is_normalized_before_synchronization(self) -> None:
        """Verify expected behavior for null parent id is normalized before
        synchronization."""
        parent_id = uuid4()
        result = FixtureParentForUpload(
            id=parent_id, parent=Parent(parent_id=NULL_ID, a="a")
        )

        assert result.parent is not None
        assert result.parent.parent_id == parent_id

    def test_mismatched_parent_ids_are_rejected(self) -> None:
        """Verify expected behavior for mismatched parent ids are rejected."""
        with pytest.raises(ValueError, match="does not match"):
            FixtureParentForUpload(id=uuid4(), parent=Parent(parent_id=uuid4(), a="a"))

    def test_duplicate_child_ids_are_rejected(self) -> None:
        """Verify expected behavior for duplicate child ids are rejected."""
        duplicate_id = uuid4()
        children = [
            make_child1(duplicate_id),
            make_child1(duplicate_id),
        ]
        with pytest.raises(ValueError, match="Duplicate ID child1_id"):
            make_parent(children1=children)

    def test_child_parent_id_must_match_parent(self) -> None:
        """Verify expected behavior for child parent id must match parent."""
        parent_id = uuid4()
        child = make_child1(parent_id=uuid4())
        with pytest.raises(ValueError, match="does not match parent.id"):
            make_parent(parent_id=parent_id, children1=[child])

    def test_duplicate_child_identifiers_are_rejected(self) -> None:
        """Verify expected behavior for duplicate child identifiers are rejected."""
        identifier = IdentifierForUpload(
            identifier_issuer_code="issuer", external_id="same"
        )
        children = [
            make_child2(identifiers=[identifier]),
            make_child2(identifiers=[identifier]),
        ]
        with pytest.raises(ValueError, match="Duplicate identifier"):
            make_parent(children2=children)

    def test_replace_child_id_updates_intra_parent_references(self) -> None:
        """Verify expected behavior for replace child id updates intra parent
        references."""
        old_id = uuid4()
        new_id = uuid4()
        child1 = make_child1(old_id)
        child2 = make_child2(child1_id=old_id)
        parent = make_parent(children1=[child1], children2=[child2])

        parent.replace_child_id(child1, new_id)

        assert child1.child1_id == new_id
        assert child2.child1_id == new_id


class TestBatchForUpload:
    """Group tests for batch for upload."""

    def test_getters_and_child_collection(self) -> None:
        """Verify expected behavior for getters and child collection."""
        child1 = make_child1()
        parent = make_parent(children1=[child1])
        batch = make_batch([parent])

        assert batch.get_parents_for_upload() == [parent]
        assert batch.get_n_parents() == 1
        assert batch.get_all_children_for_upload(Child1) == [child1]
        assert batch.get_all_children_for_upload(Child2) == []
        assert batch.get_parent_class() is FixtureParentForUpload

    def test_duplicate_child_ids_across_child_types_are_rejected(self) -> None:
        """Verify expected behavior for duplicate child ids across child types are
        rejected."""
        duplicate_id = uuid4()
        parent = make_parent(
            children1=[make_child1(duplicate_id)],
            children2=[make_child2(child_id=duplicate_id)],
        )

        with pytest.raises(ValueError, match="Duplicate child ID"):
            make_batch([parent])

    def test_duplicate_child_identifiers_across_parents_are_rejected(self) -> None:
        """Verify expected behavior for duplicate child identifiers across parents
        are rejected."""
        identifier = IdentifierForUpload(
            identifier_issuer_code="issuer", external_id="same"
        )
        parents = [
            make_parent(children2=[make_child2(identifiers=[identifier])]),
            make_parent(children2=[make_child2(identifiers=[identifier])]),
        ]

        with pytest.raises(ValueError, match="Duplicate child identifiers"):
            make_batch(parents)

    def test_link_to_child_outside_batch_is_allowed(self) -> None:
        """Verify expected behavior for link to child outside batch is allowed."""
        parent = make_parent(children2=[make_child2(child1_id=uuid4())])

        assert make_batch([parent]).get_n_parents() == 1

    def test_identifier_fields_serialize_as_strings(self) -> None:
        """Verify expected behavior for identifier fields serialize as strings."""
        child_id = uuid4()
        batch = make_batch([make_parent(children1=[make_child1(child_id)])])

        serialized = batch.model_dump(mode="json")

        assert serialized["id"] == str(batch.id)
        assert serialized["parents"][0]["id"] is None
        assert serialized["parents"][0]["children1"][0]["child1_id"] == str(child_id)


class TestChildOrderDerivation:
    """Verify ParentForUpload derives a valid foreign-key dependency order."""

    def test_base_class_has_no_children(self) -> None:
        """Verify expected behavior for base class has no children."""
        assert not ParentForUpload.get_child_order()

    def test_derived_from_entity_link(self) -> None:
        """Verify expected behavior for derived from entity link."""
        assert FixtureParentForUpload.get_child_order() == [Child1, Child2]
        assert FixtureParentForUpload.__dict__.get("CHILD_ORDER") == [Child1, Child2]

    def test_reordering_is_derived_not_coincidental(self) -> None:
        """Verify expected behavior for reordering is derived not coincidental."""

        class ReversedParentForUpload(FixtureParentForUpload):
            """Support tests involving reversed parent for upload."""

            NAME: ClassVar = "ReversedParentForUpload"
            CHILDREN_FIELD_NAME_MAP: ClassVar = {
                Child2: "children2",
                Child1: "children1",
            }
            CHILD_FOR_UPLOAD_CLASS_MAP: ClassVar = {
                Child2: Child2ForUpload,
                Child1: Child1ForUpload,
            }

        assert ReversedParentForUpload.get_child_order() == [Child1, Child2]

    def test_unconstrained_children_keep_relative_order_within_a_layer(self) -> None:
        """Verify expected behavior for unconstrained children keep relative order
        within a layer."""
        from gen_epix.commondb.domain.model import Model

        class A(Model):
            """Support tests involving a."""

            ENTITY: ClassVar = Entity(persistable=True, id_field_name="a_id")
            NAME: ClassVar = "ChildOrderA"
            a_id: UUID | None = None

        class B(Model):
            """Support tests involving b."""

            ENTITY: ClassVar = Entity(persistable=True, id_field_name="b_id")
            NAME: ClassVar = "ChildOrderB"
            b_id: UUID | None = None

        class C(Model):
            """Support tests involving c."""

            ENTITY: ClassVar = Entity(persistable=True, id_field_name="c_id")
            NAME: ClassVar = "ChildOrderC"
            c_id: UUID | None = None

        class D(Model):
            """Support tests involving d."""

            ENTITY: ClassVar = Entity(
                persistable=True,
                id_field_name="d_id",
                links=create_links({1: ("b_id", B, None)}),
            )
            NAME: ClassVar = "ChildOrderD"
            d_id: UUID | None = None
            b_id: UUID | None = None

        class P(ParentForUpload):
            """Support tests involving p."""

            NAME: ClassVar = "ChildOrderLayerParent"
            CHILDREN_FIELD_NAME_MAP: ClassVar = {A: "aa", D: "dd", B: "bb", C: "cc"}
            CHILD_FOR_UPLOAD_CLASS_MAP: ClassVar = {A: A, D: D, B: B, C: C}

        assert P.get_child_order() == [A, B, C, D]

    def test_explicit_override_is_returned_verbatim(self) -> None:
        """Verify expected behavior for explicit override is returned verbatim."""

        class OverriddenParentForUpload(FixtureParentForUpload):
            """Support tests involving overridden parent for upload."""

            NAME: ClassVar = "OverriddenParentForUpload"
            CHILD_ORDER: ClassVar = [Child2, Child1]

        assert OverriddenParentForUpload.get_child_order() == [Child2, Child1]

    def test_incomplete_override_raises(self) -> None:
        """Verify expected behavior for incomplete override raises."""

        class MissingChildParentForUpload(FixtureParentForUpload):
            """Support tests involving missing child parent for upload."""

            NAME: ClassVar = "MissingChildParentForUpload"
            CHILD_ORDER: ClassVar = [Child1]

        with pytest.raises(ValueError, match="permutation"):
            MissingChildParentForUpload.get_child_order()

    def test_override_with_duplicate_child_raises(self) -> None:
        """Verify expected behavior for override with duplicate child raises."""

        class DuplicateChildParentForUpload(FixtureParentForUpload):
            """Support tests involving duplicate child parent for upload."""

            NAME: ClassVar = "DuplicateChildParentForUpload"
            CHILD_ORDER: ClassVar = [Child1, Child1, Child2]

        with pytest.raises(ValueError, match="duplicates"):
            DuplicateChildParentForUpload.get_child_order()

    def test_cycle_falls_back_to_declaration_order_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Verify expected behavior for cycle falls back to declaration order with
        warning."""
        from gen_epix.commondb.domain.model import Model

        class CycA(Model):
            """Support tests involving cyc a."""

            ENTITY: ClassVar = Entity(persistable=True, id_field_name="a_id")
            NAME: ClassVar = "ChildOrderCycA"
            a_id: UUID | None = None
            b_id: UUID | None = None

        class CycB(Model):
            """Support tests involving cyc b."""

            ENTITY: ClassVar = Entity(persistable=True, id_field_name="b_id")
            NAME: ClassVar = "ChildOrderCycB"
            b_id: UUID | None = None
            a_id: UUID | None = None

        CycA.ENTITY.links.update(create_links({1: ("b_id", CycB, None)}))
        CycB.ENTITY.links.update(create_links({1: ("a_id", CycA, None)}))

        class CycParent(ParentForUpload):
            """Support tests involving cyc parent."""

            NAME: ClassVar = "ChildOrderCycParent"
            CHILDREN_FIELD_NAME_MAP: ClassVar = {CycA: "aa", CycB: "bb"}
            CHILD_FOR_UPLOAD_CLASS_MAP: ClassVar = {CycA: CycA, CycB: CycB}

        with caplog.at_level("WARNING"):
            order = CycParent.get_child_order()
        assert order == [CycA, CycB]
        assert "cyclic foreign keys" in caplog.text


class TestUploadResultPropagation:
    """Group tests for upload result propagation."""

    @staticmethod
    def _failed_result() -> UploadResult:
        result = UploadResult()
        result.add_error("E001", "failed")
        return result

    def test_identifier_failure_propagates_once(self) -> None:
        """Verify expected behavior for identifier failure propagates once."""
        result = UploadResultWithIdentifiers(identifiers=[self._failed_result()])

        result.propagate_identifier_failures()
        result.propagate_identifier_failures()

        assert result.status is EtlStatus.FAILED
        assert sum(log.code == "d8f21b6a" for log in result.logs) == 1

    def test_identifier_propagation_skips_when_no_failure_or_already_failed(
        self,
    ) -> None:
        """Verify expected behavior for identifier propagation skips when no failure
        or already failed."""
        successful = UploadResultWithIdentifiers(identifiers=[UploadResult()])
        already_failed = UploadResultWithIdentifiers()
        already_failed.add_error("E002", "already failed")

        successful.propagate_identifier_failures()
        already_failed.propagate_identifier_failures()

        assert successful.status is EtlStatus.PENDING
        assert len(already_failed.logs) == 1

    def test_child_failure_propagates_through_parent(self) -> None:
        """Verify expected behavior for child failure propagates through parent."""
        parent_result = FixtureParentUploadResult(
            children2=[UploadResultWithIdentifiers(identifiers=[self._failed_result()])]
        )

        parent_result.propagate_child_failures()

        assert parent_result.status is EtlStatus.FAILED
        assert parent_result.has_log_code("6a1f3d0c")
        assert parent_result.children2 is not None
        assert parent_result.children2[0].status is EtlStatus.FAILED

    def test_child_propagation_skips_zero_and_existing_failures(self) -> None:
        """Verify expected behavior for child propagation skips zero and existing
        failures."""
        no_failure = FixtureParentUploadResult(children1=[UploadResult()])
        already_failed = FixtureParentUploadResult()
        already_failed.add_error("E003", "already failed")

        no_failure.propagate_child_failures()
        already_failed.propagate_child_failures()

        assert no_failure.status is EtlStatus.PENDING
        assert len(already_failed.logs) == 1

    def test_data_issues_add_sorted_logs_and_filter_errors(self) -> None:
        """Verify expected behavior for data issues add sorted logs and filter
        errors."""
        result = FixtureParentUploadResult(
            data_issues=[
                make_data_issue(DataIssueType.INVALID, "Z_ERROR"),
                make_data_issue(DataIssueType.CONFLICT, "A_ERROR"),
                make_data_issue(DataIssueType.MISSING, "WARNING"),
                make_data_issue(DataIssueType.DERIVED, "INFO"),
                make_data_issue(DataIssueType.TRANSFORMED, "INFO"),
            ]
        )

        result.update_status_with_data_issues()

        assert result.status is EtlStatus.FAILED
        assert [x.code for x in result.get_error_data_issues()] == [
            "Z_ERROR",
            "A_ERROR",
        ]
        assert next(x for x in result.logs if x.code == "d3f5c1a2").message.endswith(
            "A_ERROR, Z_ERROR"
        )
        assert result.has_log_code("b4e6d2c3")
        assert result.has_log_code("c5d7e8f9")

    def test_convert_status_updates_parent_children_and_identifiers(self) -> None:
        """Verify expected behavior for convert status updates parent children and
        identifiers."""
        child_identifier = UploadResult(status=EtlStatus.PENDING)
        child = UploadResultWithIdentifiers(
            status=EtlStatus.PENDING, identifiers=[child_identifier]
        )
        parent_identifier = UploadResult(status=EtlStatus.PENDING)
        unchanged = UploadResult(status=EtlStatus.CREATED)
        result = FixtureParentUploadResult(
            status=EtlStatus.PENDING,
            identifiers=[parent_identifier],
            children1=[child, unchanged],
        )

        result.convert_status(EtlStatus.PENDING, EtlStatus.SKIPPED)

        assert result.status is EtlStatus.SKIPPED
        assert parent_identifier.status is EtlStatus.SKIPPED
        assert child.status is EtlStatus.SKIPPED
        assert child_identifier.status is EtlStatus.SKIPPED
        assert unchanged.status is EtlStatus.CREATED

    def test_status_count_includes_child_and_identifier_results(self) -> None:
        """Verify expected behavior for status count includes child and identifier
        results."""
        child = UploadResultWithIdentifiers(
            status=EtlStatus.CREATED,
            identifiers=[UploadResult(status=EtlStatus.UPDATED)],
        )
        result = FixtureParentUploadResult(
            status=EtlStatus.PROCESSED,
            identifiers=[UploadResult(status=EtlStatus.SKIPPED)],
            children1=[UploadResult(status=EtlStatus.PENDING)],
            children2=[child],
        )

        counts = result.get_status_count()
        without_self = result.get_status_count(include_self=False)

        assert counts[EtlStatus.PROCESSED] == 1
        assert counts[EtlStatus.PENDING] == 1
        assert counts[EtlStatus.CREATED] == 1
        assert counts[EtlStatus.UPDATED] == 1
        assert counts[EtlStatus.SKIPPED] == 1
        assert without_self[EtlStatus.PROCESSED] == 0


class TestBatchUploadResult:
    """Group tests for batch upload result."""

    @staticmethod
    def _result(
        parent_statuses: list[EtlStatus],
        batch_status: EtlStatus = EtlStatus.PENDING,
    ) -> ParentBatchUploadResult:
        parents = []
        for status in parent_statuses:
            parent_result = FixtureParentUploadResult()
            if status is EtlStatus.FAILED:
                parent_result.add_error("E001", "failed")
            else:
                parent_result.status = status
            parents.append(parent_result)
        return ParentBatchUploadResult(status=batch_status, parents=parents)

    @pytest.mark.parametrize(
        ("parent_statuses", "expected"),
        [
            ([], EtlStatus.SKIPPED),
            ([EtlStatus.SKIPPED, EtlStatus.SKIPPED], EtlStatus.SKIPPED),
            ([EtlStatus.CREATED, EtlStatus.CREATED], EtlStatus.CREATED),
            ([EtlStatus.UPDATED], EtlStatus.UPDATED),
            ([EtlStatus.CREATED, EtlStatus.UPDATED], EtlStatus.PROCESSED),
            ([EtlStatus.CREATED, EtlStatus.FAILED], EtlStatus.FAILED),
        ],
        ids=["empty", "all-skipped", "all-created", "all-updated", "mixed", "failed"],
    )
    def test_resolve_status_aggregates_parent_results(
        self, parent_statuses: list[EtlStatus], expected: EtlStatus
    ) -> None:
        """Verify expected behavior for resolve status aggregates parent results."""
        result = self._result(parent_statuses)

        result.resolve_status()

        assert result.status is expected
        assert (result.has_errors()) is (expected is EtlStatus.FAILED)

    def test_resolve_status_keeps_explicit_status(self) -> None:
        """Verify expected behavior for resolve status keeps explicit status."""
        result = self._result([EtlStatus.FAILED], batch_status=EtlStatus.CREATED)

        result.resolve_status()

        assert result.status is EtlStatus.CREATED

    def test_get_parent_results_and_nested_status_count(self) -> None:
        """Verify expected behavior for get parent results and nested status count."""
        result = self._result([EtlStatus.CREATED, EtlStatus.UPDATED])

        assert result.get_parent_results() == result.parents
        counts = result.get_status_count()
        assert counts[EtlStatus.PENDING] == 1
        assert counts[EtlStatus.CREATED] == 1
        assert counts[EtlStatus.UPDATED] == 1
        assert result.get_status_count(include_self=False)[EtlStatus.PENDING] == 0


def _concrete_parent_upload_result_classes() -> list[type[ParentUploadResult]]:
    """Return every ParentUploadResult subclass that is bound to a payload class."""
    classes: list[type[ParentUploadResult]] = []
    pending: list[type[ParentUploadResult]] = [ParentUploadResult]
    while pending:
        result_class = pending.pop()
        pending.extend(result_class.__subclasses__())
        if result_class.PARENT_FOR_UPLOAD_CLASS is not None:
            classes.append(result_class)
    return sorted(classes, key=lambda x: f"{x.__module__}.{x.__qualname__}")


def _child_result_field_cases() -> list[Any]:
    cases = []
    for result_class in _concrete_parent_upload_result_classes():
        parent_for_upload_class = result_class.PARENT_FOR_UPLOAD_CLASS
        for (
            child_model_class,
            field_name,
        ) in parent_for_upload_class.CHILDREN_FIELD_NAME_MAP.items():
            child_for_upload_class = parent_for_upload_class.CHILD_FOR_UPLOAD_CLASS_MAP[
                child_model_class
            ]
            cases.append(
                pytest.param(
                    result_class,
                    field_name,
                    child_for_upload_class,
                    id=f"{result_class.__module__}.{result_class.__name__}.{field_name}",
                )
            )
    return cases


class TestChildResultFieldTypes:
    """Child result fields must be declared with the result type the uploader builds.

    The uploader builds an UploadResultWithIdentifiers for every child whose
    for-upload class has identifiers. Pydantic serializes by the declared field
    type, so a field declared as list[UploadResult] drops the nested identifier
    results from the API response.
    """

    def test_all_known_parent_upload_results_are_checked(self) -> None:
        """Verify expected behavior for all known parent upload results are checked."""
        classes = _concrete_parent_upload_result_classes()
        for result_class in (
            CaseUploadResult,
            FixtureParentUploadResult,
            PersonUploadResult,
            SampleUploadResult,
        ):
            assert result_class in classes

    @pytest.mark.parametrize(
        ("result_class", "field_name", "child_for_upload_class"),
        _child_result_field_cases(),
    )
    def test_child_result_field_matches_child_identifiers(
        self,
        result_class: type[ParentUploadResult],
        field_name: str,
        child_for_upload_class: type,
    ) -> None:
        """Verify expected behavior for child result field matches child identifiers."""
        annotation = result_class.model_fields[field_name].annotation
        (list_type,) = [x for x in get_args(annotation) if x is not type(None)]
        (item_type,) = get_args(list_type)
        expected_item_type = (
            UploadResultWithIdentifiers
            if issubclass(child_for_upload_class, IdentifiersMixin)
            else UploadResult
        )
        assert item_type is expected_item_type, (
            f"{result_class.__name__}.{field_name} must be declared as "
            f"list[{expected_item_type.__name__}] | None, got {annotation}"
        )


def test_child_identifier_results_survive_serialization() -> None:
    """Verify expected behavior for child identifier results survive serialization."""
    identifier_result = UploadResult()
    identifier_result.add_error("0561ecd7", "Identifier refers to another object")
    child_result = UploadResultWithIdentifiers(identifiers=[identifier_result])
    parent_result = FixtureParentUploadResult(children2=[child_result])
    parent_result.propagate_child_failures()

    restored = FixtureParentUploadResult.model_validate_json(
        parent_result.model_dump_json()
    )

    assert restored.children2 is not None
    restored_child = restored.children2[0]
    assert restored_child.has_log_code("d8f21b6a")
    assert restored_child.identifiers is not None
    assert restored_child.identifiers[0].has_log_code("0561ecd7")


def _make_rolled_back_result() -> FixtureParentUploadResult:
    """A parent result with a stored result of each kind in its tree."""
    return FixtureParentUploadResult(
        status=EtlStatus.CREATED,
        identifiers=[UploadResult(status=EtlStatus.CREATED)],
        children2=[
            UploadResultWithIdentifiers(
                status=EtlStatus.UPDATED,
                identifiers=[UploadResult(status=EtlStatus.CREATED)],
            ),
            UploadResultWithIdentifiers(status=EtlStatus.SKIPPED),
        ],
    )


def test_mark_rolled_back_fails_every_stored_result() -> None:
    """Verify expected behavior for mark rolled back fails every stored result."""
    parent_result = _make_rolled_back_result()

    parent_result.mark_rolled_back()

    assert parent_result.children2 is not None
    stored_results = [
        parent_result,
        *(parent_result.identifiers or []),
        parent_result.children2[0],
        *(parent_result.children2[0].identifiers or []),
    ]
    for result in stored_results:
        assert result.status == EtlStatus.FAILED
        assert result.has_log_code("70eb9e8b")
    skipped_result = parent_result.children2[1]
    assert skipped_result.status == EtlStatus.SKIPPED
    assert not skipped_result.has_log_code("70eb9e8b")


def test_mark_rolled_back_without_children_leaves_child_results() -> None:
    """Verify expected behavior for mark rolled back without children leaves child
    results."""
    parent_result = _make_rolled_back_result()

    parent_result.mark_rolled_back(include_children=False)

    assert parent_result.status == EtlStatus.FAILED
    assert parent_result.identifiers is not None
    assert parent_result.identifiers[0].status == EtlStatus.FAILED
    assert parent_result.children2 is not None
    child_result = parent_result.children2[0]
    assert child_result.status == EtlStatus.UPDATED
    assert child_result.identifiers is not None
    assert child_result.identifiers[0].status == EtlStatus.CREATED

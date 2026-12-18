"""Implement seqdb sequence service behavior for services.seq.upload_verify_batch_seq_categories.

A sample batch may carry the sequence categories its classifications reference (see
UploadSamplesCommand). A category whose code is already stored is skipped, and the
stored one is used. The others are kept as pending link objects of the uploader, so that
the classifications resolve their codes as if they were stored, until the upsert creates
them.
"""

from collections import Counter
from typing import cast
from uuid import UUID

from gen_epix import fastapp
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.services import BatchUploader
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.filter import (
    CompositeFilter,
    LogicalOperator,
    StringSetFilter,
    UuidSetFilter,
)
from gen_epix.seqdb.domain import command, model


def _verify_batch_seq_categories(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: fastapp.BaseUnitOfWork,
) -> bool:
    """Verify the batch categories and keep the new ones as pending.

    The set codes are resolved to set ids first, and the ids are derived. A batch
    category whose code is stored in the same set is skipped, also when its name
    differs: the stored category wins. A stored category with the same code in another
    set, or with the same name and another code, is a conflict. Unknown set codes,
    wrong ids and conflicts are batch-level errors.

    Args:
        self: Batch uploader whose pending link objects receive the new categories.
        cmd: Upload command holding the batch categories.
        batch_result: Batch result that receives the batch-level errors and infos.
        uow: Active persistence unit of work.

    Returns:
        Whether every batch category is either already stored or accepted as new.
    """
    seq_categories = cmd.sample_batch.seq_categories or []
    if not seq_categories:
        return True
    user_id = cmd.user.id if cmd.user else None

    if not _resolve_set_codes(self, uow, user_id, seq_categories, batch_result):
        return False
    stored_categories = _read_matching_categories(self, uow, user_id, seq_categories)
    success = True
    new_categories: list[model.SeqCategoryForUpload] = []
    for seq_category in seq_categories:
        matches = [
            x
            for x in stored_categories
            if x.id == seq_category.id
            or x.code == seq_category.code
            or x.name == seq_category.name
        ]
        if not matches:
            new_categories.append(seq_category)
            continue
        conflicts = [
            x
            for x in matches
            if x.code != seq_category.code
            or x.seq_category_set_id != seq_category.seq_category_set_id
        ]
        if conflicts:
            success = False
            for conflict in conflicts:
                batch_result.add_error(
                    code="5c1e7a92",
                    message=f"Batch seq category {_describe(seq_category)} conflicts "
                    f"with stored seq category {_describe(conflict)}",
                )
            continue
        batch_result.add_info(
            code="2b9d4c61",
            message=f"Batch seq category {_describe(seq_category)} is already "
            "stored, skipped",
        )

    success &= _verify_new_categories_unique(new_categories, batch_result)
    if not success:
        return False
    self.pending_link_objs[model.SeqCategory] = [
        x.to_seq_category() for x in new_categories
    ]
    return True


def _resolve_set_codes(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    seq_categories: list[model.SeqCategoryForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Fill in the set id and set code of each batch category and derive its id.

    A category may give its set by code, by id or by both. A set code or set id that is
    not stored, a set id and code that are not of the same set, or a given id that
    differs from the one derived from the set code and code, is a batch-level error.

    Returns:
        Whether every set was resolved and every id is the derived one.
    """
    stored_sets = _read_category_sets(self, uow, user_id, seq_categories)
    code_id_map: dict[str, UUID] = {row[1]: row[0] for row in stored_sets}
    id_code_map: dict[UUID, str] = {row[0]: row[1] for row in stored_sets}
    success = True
    for seq_category in seq_categories:
        success &= _resolve_set_code(
            seq_category, code_id_map, id_code_map, batch_result
        )
    return success


def _read_category_sets(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    seq_categories: list[model.SeqCategoryForUpload],
) -> list[tuple[UUID, str]]:
    """Read the id and code of the stored sets the batch categories give by code or id."""
    codes = {x.seq_category_set_code for x in seq_categories if x.seq_category_set_code}
    ids = {x.seq_category_set_id for x in seq_categories} - {NULL_ID}
    code_filter = (
        StringSetFilter(key="code", members=frozenset(codes)) if codes else None
    )
    id_filter = UuidSetFilter(key="id", members=frozenset(ids)) if ids else None
    set_filter = (
        CompositeFilter(operator=LogicalOperator.OR, filters=[code_filter, id_filter])
        if code_filter and id_filter
        else code_filter or id_filter
    )
    if not set_filter:
        return []
    # read_fields returns an iterator; the caller builds two maps from the rows
    return [
        (row[0], row[1])
        for row in self.service.repository.read_fields(
            uow, user_id, model.SeqCategorySet, ["id", "code"], filter=set_filter
        )
    ]


def _resolve_set_code(
    seq_category: model.SeqCategoryForUpload,
    code_id_map: dict[str, UUID],
    id_code_map: dict[UUID, str],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Fill in the set id and set code of one batch category and derive its id.

    Returns:
        Whether its set was resolved and its id is the derived one.
    """
    given_code = seq_category.seq_category_set_code
    given_id = seq_category.seq_category_set_id
    set_id = code_id_map.get(given_code) if given_code else given_id
    set_code = id_code_map.get(set_id) if set_id is not None else None
    if set_id is None or set_code is None or given_id not in (NULL_ID, set_id):
        batch_result.add_error(
            code="7e3f0b58",
            message=_unknown_set_message(seq_category, set_code),
        )
        return False
    seq_category.seq_category_set_id = set_id
    seq_category.seq_category_set_code = set_code
    derived_id = model.SeqCategory.derive_id(set_code, seq_category.code)
    if seq_category.id == NULL_ID:
        seq_category.id = derived_id
    elif seq_category.id != derived_id:
        batch_result.add_error(
            code="3d0ca11d",
            message=f"Batch seq category {_describe(seq_category)} has id "
            f"{seq_category.id}, but its set code and code derive id {derived_id}",
        )
        return False
    return True


def _unknown_set_message(
    seq_category: model.SeqCategoryForUpload, set_code: str | None
) -> str:
    """Return the message for a batch category whose set is not resolved.

    Args:
        seq_category: The batch category, with its set code and set id as given.
        set_code: The stored code of the set the category resolved to, if any.
    """
    given_code = seq_category.seq_category_set_code
    given_id = seq_category.seq_category_set_id
    given_set = (
        f"seq_category_set_code {given_code}"
        if given_code
        else f"seq_category_set_id {given_id}"
    )
    with_id = (
        f" with id {given_id}"
        if given_code and given_id != NULL_ID and set_code is not None
        else ""
    )
    return (
        f"Batch seq category {_describe(seq_category)} has {given_set}, "
        f"which is not a stored SeqCategorySet{with_id}"
    )


def _read_matching_categories(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    seq_categories: list[model.SeqCategoryForUpload],
) -> list[model.SeqCategory]:
    """Read the stored categories with the id, the code or the name of a batch one."""
    query_filter = CompositeFilter(
        operator=LogicalOperator.OR,
        filters=[
            UuidSetFilter(key="id", members=frozenset(x.id for x in seq_categories)),
            StringSetFilter(
                key="code", members=frozenset(x.code for x in seq_categories)
            ),
            StringSetFilter(
                key="name", members=frozenset(x.name for x in seq_categories)
            ),
        ],
    )
    stored_categories: list[model.SeqCategory] = self.service.repository.crud(  # type: ignore[assignment]
        uow,
        user_id,
        model.SeqCategory,
        CrudOperation.READ_ALL,
        filter=query_filter,
    )
    return stored_categories


def _verify_new_categories_unique(
    new_categories: list[model.SeqCategoryForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Reject new batch categories that share their name.

    Their codes are unique already, by the batch's model validation.
    """
    name_counts = Counter(x.name for x in new_categories)
    success = True
    for seq_category in new_categories:
        if name_counts[seq_category.name] > 1:
            success = False
            batch_result.add_error(
                code="99dc290b",
                message=f"Batch seq category {_describe(seq_category)} conflicts with "
                "another batch seq category with the same name",
            )
    return success


def _get_pending_category_set_ids(self: BatchUploader) -> dict[UUID, UUID]:
    """Return the set id of each pending (new) batch category, by category id."""
    pending_categories = cast(
        list[model.SeqCategory], self.pending_link_objs.get(model.SeqCategory, [])
    )
    return {cast(UUID, x.id): x.seq_category_set_id for x in pending_categories}


def _describe(seq_category: model.SeqCategory) -> str:
    """Return a short description of a category for messages."""
    return (
        f"{seq_category.code} (id {seq_category.id}, name {seq_category.name!r}, "
        f"seq_category_set_id {seq_category.seq_category_set_id})"
    )

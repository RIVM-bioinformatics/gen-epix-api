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
    """Fill in the set id of each batch category from its set code and derive its id.

    A set code that is not stored, a given set id that is not the id of the set with
    that code, or a given id that differs from the derived one, is a batch-level error.

    Returns:
        Whether every set code was resolved and every id is the derived one.
    """
    codes = {x.seq_category_set_code for x in seq_categories if x.seq_category_set_code}
    code_id_map: dict[str, UUID] = {}
    if codes:
        code_id_map = {
            row[1]: row[0]
            for row in self.service.repository.read_fields(
                uow,
                user_id,
                model.SeqCategorySet,
                ["id", "code"],
                filter=StringSetFilter(key="code", members=frozenset(codes)),
            )
        }
    success = True
    for seq_category in seq_categories:
        set_code = seq_category.seq_category_set_code
        if set_code:
            set_id = code_id_map.get(set_code)
            if set_id is None or seq_category.seq_category_set_id not in (
                NULL_ID,
                set_id,
            ):
                success = False
                batch_result.add_error(
                    code="7e3f0b58",
                    message=f"Batch seq category {_describe(seq_category)} has "
                    f"seq_category_set_code {set_code}, which is not a stored "
                    "SeqCategorySet"
                    + (
                        ""
                        if set_id is None
                        else f" with id {seq_category.seq_category_set_id}"
                    ),
                )
                continue
            seq_category.seq_category_set_id = set_id
        derived_id = model.SeqCategory.derive_id(
            seq_category.seq_category_set_id, seq_category.code
        )
        if seq_category.id == NULL_ID:
            seq_category.id = derived_id
        elif seq_category.id != derived_id:
            success = False
            batch_result.add_error(
                code="3d0ca11d",
                message=f"Batch seq category {_describe(seq_category)} has id "
                f"{seq_category.id}, but its set id and code derive id {derived_id}",
            )
    return success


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

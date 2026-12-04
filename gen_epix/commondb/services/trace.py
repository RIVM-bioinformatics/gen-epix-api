"""Implement the trace-field behavior shared by the apps.

Each app registers a handler for its own `AddTracesCommand` subclasses that
calls `add_traces` with its service, and mixes `AddOnlyFieldsCrudMixin` into the
services that hold models with trace fields, so that CRUD updates keep them.
"""

from collections.abc import Iterable
from typing import Any, ClassVar
from uuid import UUID

from gen_epix.commondb.domain.command.trace import AddTracesCommand
from gen_epix.commondb.domain.model.trace import TraceUpdateResult
from gen_epix.commondb.services.upload import BatchUploader
from gen_epix.fastapp import BaseService, CrudCommand, CrudOperation, Model
from gen_epix.fastapp.domain import Link
from gen_epix.fastapp.model import ModelFieldProps
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import UuidSetFilter

_UPSERT_OPERATIONS = frozenset({CrudOperation.UPSERT_ONE, CrudOperation.UPSERT_SOME})

# The number of IDs per read. A read by ID filter is one IN over all its IDs, and
# SQL Server refuses a statement with more than 2100 parameters. Equal to the SQL
# repository's default for its own reads by ID.
MAX_IDS_PER_READ = 1000


def read_by_ids(
    service: BaseService[Any],
    uow: BaseUnitOfWork,
    user_id: UUID | None,
    model_class: type[Model],
    obj_ids: Iterable[UUID],
) -> list[Model]:
    """Read the objects with the given IDs that exist, in chunks of IDs.

    Every chunk is read in the given unit of work, so in one transaction. Unlike a
    READ_SOME, an ID that does not exist is not an error: it is left out.

    Args:
        service: The service of the app that holds `model_class`.
        uow: The unit of work to read in.
        user_id: The ID of the user reading, if any.
        model_class: The model to read.
        obj_ids: The IDs to read.

    Returns:
        The objects that exist, in no particular order.
    """
    assert model_class.ENTITY is not None
    id_field_name = model_class.ENTITY.id_field_name
    assert id_field_name is not None
    unique_ids = list(dict.fromkeys(obj_ids))
    objs: list[Model] = []
    for chunk_start in range(0, len(unique_ids), MAX_IDS_PER_READ):
        chunk_ids = unique_ids[chunk_start : chunk_start + MAX_IDS_PER_READ]
        objs.extend(
            service.repository.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.READ_ALL,
                filter=UuidSetFilter(key=id_field_name, members=frozenset(chunk_ids)),
            )
        )
    return objs


def add_traces(service: BaseService[Any], cmd: AddTracesCommand) -> TraceUpdateResult:
    """Add the trace entries of the command to the objects that exist.

    The objects are read and the changed ones written back in one unit of work,
    so entries added concurrently by another request are not lost within it.

    Args:
        service: The service of the app that holds `cmd.MODEL_CLASS`.
        cmd: The traces to add, per object ID and trace field.

    Returns:
        The requested object IDs, split into updated, unchanged and missing.
    """
    if not cmd.traces:
        return TraceUpdateResult()
    with service.repository.uow() as uow:
        return add_traces_in_uow(
            service,
            uow,
            cmd.user.id if cmd.user else None,
            cmd.MODEL_CLASS,
            cmd.traces,
        )


def add_traces_in_uow(
    service: BaseService[Any],
    uow: BaseUnitOfWork,
    user_id: UUID | None,
    model_class: type[Model],
    traces: dict[UUID, dict[str, dict[UUID, UUID | None]]],
) -> TraceUpdateResult:
    """Add trace entries to the objects that exist, in a given unit of work.

    Only the trace fields change. The entries are merged with
    `BatchUploader.add_to_sub_field_dict`, the same add-only merge a batch upload
    applies to trace fields.

    Args:
        service: The service of the app that holds `model_class`.
        uow: The unit of work to read and write in.
        user_id: The ID of the user adding the traces, if any.
        model_class: The model that holds the trace fields.
        traces: The entries to add, per object ID and trace field.

    Returns:
        The requested object IDs, split into updated, unchanged and missing.
    """
    assert model_class.ENTITY is not None
    id_field_name = model_class.ENTITY.id_field_name
    assert id_field_name is not None
    requested_ids: list[UUID] = list(traces)
    result = TraceUpdateResult()
    if not requested_ids:
        return result
    existing_objs = read_by_ids(service, uow, user_id, model_class, requested_ids)
    existing_obj_by_id = {getattr(x, id_field_name): x for x in existing_objs}
    updated_objs = []
    for obj_id in requested_ids:
        obj = existing_obj_by_id.get(obj_id)
        if obj is None:
            result.missing_ids.append(obj_id)
            continue
        is_updated = False
        for field_name, entries in traces[obj_id].items():
            trace = getattr(obj, field_name)
            if trace is None:
                trace = {}
                setattr(obj, field_name, trace)
            is_updated |= BatchUploader.add_to_sub_field_dict(trace, entries)
        if is_updated:
            updated_objs.append(obj)
            result.updated_ids.append(obj_id)
        else:
            result.unchanged_ids.append(obj_id)
    if updated_objs:
        service.repository.crud(
            uow,
            user_id,
            model_class,
            CrudOperation.UPDATE_SOME,
            objs=updated_objs,
        )
    return result


class AddOnlyFieldsCrudMixin:
    """Keeps the stored entries of add-only sub field dicts on CRUD updates.

    A CRUD update or upsert replaces the whole object, so a caller that does not
    know an object's trace fields, such as a job that recomputes cohorts, would
    otherwise wipe them. With this mixin, the stored entries of every field with
    `ModelFieldProps.is_sub_field_dict_add_only` are merged into the incoming
    objects first, in the same unit of work, with the add-only merge of
    `BatchUploader.add_to_sub_field_dict`. The incoming entries are added; none
    are removed.

    Mix in before the service base class, and set `STORED_MODEL_FIELD_PROPS` to the
    app's stored model field properties.
    """

    # Must be set in the service class
    STORED_MODEL_FIELD_PROPS: ClassVar[
        dict[type[Model], dict[str, ModelFieldProps]]
    ] = {}

    def crud_repository(
        self,
        uow: BaseUnitOfWork,
        cmd: CrudCommand,
        links: dict[int, Link] | None = None,
    ) -> Any:
        """Merge the stored add-only fields into updated objects, then call the parent."""
        if cmd.is_update() or cmd.operation in _UPSERT_OPERATIONS:
            self._merge_stored_add_only_fields(uow, cmd)
        return super().crud_repository(uow, cmd, links=links)  # type: ignore[misc]

    def _merge_stored_add_only_fields(
        self, uow: BaseUnitOfWork, cmd: CrudCommand
    ) -> None:
        """Merge the stored entries of add-only fields into the command's objects."""
        model_class = cmd.MODEL_CLASS
        field_names = [
            field_name
            for field_name, field_props in self.STORED_MODEL_FIELD_PROPS.get(
                model_class, {}
            ).items()
            if field_props.is_sub_field_dict_add_only
        ]
        if not field_names or cmd.objs is None:
            return
        assert model_class.ENTITY is not None
        id_field_name = model_class.ENTITY.id_field_name
        assert id_field_name is not None
        objs = cmd.objs if isinstance(cmd.objs, list) else [cmd.objs]
        obj_ids = {
            obj_id
            for obj_id in (getattr(x, id_field_name) for x in objs)
            if obj_id is not None
        }
        if not obj_ids:
            return
        service: BaseService = self  # type: ignore[assignment]
        stored_objs = read_by_ids(
            service, uow, cmd.user.id if cmd.user else None, model_class, obj_ids
        )
        stored_obj_by_id = {getattr(x, id_field_name): x for x in stored_objs}
        for obj in objs:
            stored_obj = stored_obj_by_id.get(getattr(obj, id_field_name))
            if stored_obj is None:
                continue
            for field_name in field_names:
                merged = dict(getattr(stored_obj, field_name) or {})
                BatchUploader.add_to_sub_field_dict(
                    merged, getattr(obj, field_name) or {}
                )
                setattr(obj, field_name, merged)

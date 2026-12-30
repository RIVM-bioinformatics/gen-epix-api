"""Implement the trace-field behavior shared by the apps.

Each app registers a handler for its own `AddTracesCommand` subclasses that
calls `TracebackHandler.add_traces` with its service. The services that hold
models with trace fields override `crud_repository` to call
`TracebackHandler.keep_stored_traces` on CRUD updates, so those keep the stored
traces.
"""

from collections.abc import Iterable
from typing import Any, ClassVar, cast
from uuid import UUID

from gen_epix.commondb.domain.command.trace import AddTracesCommand
from gen_epix.commondb.domain.model.trace import TraceUpdateResult
from gen_epix.commondb.services.upload import BatchUploader
from gen_epix.fastapp import BaseService, CrudCommand, CrudOperation, Model
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import UuidSetFilter


class TracebackHandler:
    """Provide shared static operations for objects with trace fields."""

    _UPSERT_OPERATIONS: ClassVar[frozenset[CrudOperation]] = frozenset(
        {CrudOperation.UPSERT_ONE, CrudOperation.UPSERT_SOME}
    )

    @classmethod
    def add_traces(
        cls, service: BaseService[Any], cmd: AddTracesCommand
    ) -> TraceUpdateResult:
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
            return cls.add_traces_in_uow(
                service,
                uow,
                cmd.user.id if cmd.user else None,
                cmd.MODEL_CLASS,
                cmd.traces,
            )

    @classmethod
    def add_traces_in_uow(
        cls,
        service: BaseService[Any],
        uow: BaseUnitOfWork,
        user_id: UUID | None,
        model_class: type[Model],
        traces: dict[UUID, dict[str, dict[UUID, UUID]]],
    ) -> TraceUpdateResult:
        """Add trace entries to the objects that exist, in a given unit of work.

        Only the trace fields change. The entries are merged with
        `BatchUploader.update_sub_field_dict`, the same merge a batch upload applies to
        sub field dicts. Trace values are never None, so no entry is removed.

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
        # Batch the lookup so missing IDs can be reported without separate reads.
        existing_objs = cls._read_by_ids(
            service, uow, user_id, model_class, requested_ids
        )
        existing_obj_by_id = {getattr(x, id_field_name): x for x in existing_objs}
        updated_objs = []
        # Repository read order is unspecified; classify IDs in request order.
        for obj_id in requested_ids:
            obj = existing_obj_by_id.get(obj_id)
            if obj is None:
                result.missing_ids.append(obj_id)
                continue
            if cls._add_traces_to_object(obj, traces[obj_id]):
                updated_objs.append(obj)
                result.updated_ids.append(obj_id)
            else:
                result.unchanged_ids.append(obj_id)
        if updated_objs:
            # Persist only objects whose trace fields actually changed.
            service.repository.crud(
                uow,
                user_id,
                model_class,
                CrudOperation.UPDATE_SOME,
                objs=updated_objs,
            )
        return result

    @classmethod
    def keep_stored_traces(
        cls,
        service: BaseService[Any],
        uow: BaseUnitOfWork,
        cmd: CrudCommand,
        field_names: Iterable[str],
    ) -> None:
        """Merge the stored entries of trace fields into the objects of a CRUD update.

        A CRUD update or upsert replaces the whole object, so a caller that does not
        know an object's traces, such as a job that recomputes cohorts, would otherwise
        wipe them. Call this from `crud_repository`, so that the read is in the same
        unit of work as the write. The incoming entries are added to the stored ones;
        none are removed. Other operations are left alone.

        Args:
            service: The service of the app that holds the command's model.
            uow: The unit of work of the CRUD operation.
            cmd: The CRUD command, whose objects get the stored entries.
            field_names: The trace fields of the command's model.
        """
        # Only updates and upserts can overwrite traces already stored.
        if not (cmd.is_update() or cmd.operation in cls._UPSERT_OPERATIONS):
            return
        if cmd.objs is None:
            return
        model_class = cmd.MODEL_CLASS
        assert model_class.ENTITY is not None
        id_field_name = model_class.ENTITY.id_field_name
        assert id_field_name is not None
        objs = cmd.objs if isinstance(cmd.objs, list) else [cmd.objs]
        # New objects without IDs cannot have stored traces to preserve.
        obj_ids = {
            obj_id
            for obj_id in (getattr(x, id_field_name) for x in objs)
            if obj_id is not None
        }
        if not obj_ids:
            return
        user_id = cast(UUID | None, cmd.user.id if cmd.user else None)
        # Read in the caller's unit of work so this merge stays with its write.
        stored_objs = cls._read_by_ids(service, uow, user_id, model_class, obj_ids)
        stored_obj_by_id = {getattr(x, id_field_name): x for x in stored_objs}
        for obj in objs:
            stored_obj = stored_obj_by_id.get(getattr(obj, id_field_name))
            if stored_obj is None:
                continue
            for field_name in field_names:
                # Preserve persisted entries, then add incoming ones without deleting.
                merged = dict(getattr(stored_obj, field_name) or {})
                BatchUploader.update_sub_field_dict(
                    merged, getattr(obj, field_name) or {}
                )
                setattr(obj, field_name, merged)

    @classmethod
    def _read_by_ids(
        cls,
        service: BaseService[Any],
        uow: BaseUnitOfWork,
        user_id: UUID | None,
        model_class: type[Model],
        obj_ids: Iterable[UUID],
    ) -> list[Model]:
        """Read the objects with the given IDs that exist.

        Unlike a READ_SOME, an ID that does not exist is not an error: it is left out.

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
        unique_ids = frozenset(obj_ids)
        if not unique_ids:
            return []
        objs: list[Model] = service.repository.crud(
            uow,
            user_id,
            model_class,
            CrudOperation.READ_ALL,
            filter=UuidSetFilter(key=id_field_name, members=unique_ids),
        )
        return objs

    @classmethod
    def _add_traces_to_object(
        cls,
        obj: Model,
        traces: dict[str, dict[UUID, UUID]],
    ) -> bool:
        """Merge the trace entries into one object in place.

        Args:
            obj: The object whose trace fields are updated.
            traces: Trace entries per trace-field name.

        Returns:
            Whether any trace entry was added.
        """
        is_updated = False
        for field_name, entries in traces.items():
            trace = getattr(obj, field_name)
            if trace is None:
                trace = {}
                setattr(obj, field_name, trace)
            is_updated |= BatchUploader.update_sub_field_dict(trace, entries)
        return is_updated

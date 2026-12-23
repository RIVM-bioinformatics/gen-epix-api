"""Provide seqdb persistence behavior for repositories.seq_sa."""

from collections.abc import Callable, Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any, cast
from uuid import UUID

import sqlalchemy as sa

import gen_epix.seqdb.repositories.sa_model as sa_model
from gen_epix.fastapp import BaseUnitOfWork, IsolationLevel
from gen_epix.fastapp.repositories import SARepository, SAUnitOfWork
from gen_epix.fastapp.repositories.sa import ServerUtcCurrentTime
from gen_epix.seqdb.domain import enum, exc, model
from gen_epix.seqdb.domain.repository import BaseSeqRepository


class SeqSARepository(SARepository, BaseSeqRepository):
    """Encapsulates seqdb persistence behavior for sequence repositories using SQLAlchemy backends."""

    DEFAULT_ISOLATION_LEVEL = IsolationLevel.REPEATABLE_READ

    def read_ref_seqs(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> list[model.RefSeq]:
        """Read reference sequences by identifier in the active transaction."""
        assert isinstance(uow, SAUnitOfWork)
        return cast(
            list[model.RefSeq],
            self.read_some(model.RefSeq, ref_seq_ids, session=uow.session),
        )

    def get_sample_ids_modified_in_range(
        self,
        uow: BaseUnitOfWork,
        modified_since: datetime | None = None,
        modified_until: datetime | None = None,
    ) -> list[UUID]:
        """Return samples modified directly or through linked records in a time range."""
        assert isinstance(uow, SAUnitOfWork)
        modified_sample_ids: set[UUID] = set()
        for model_class in [model.Sample] + model.FullSample.DATA_CLASSES:
            sa_model_class = sa_model.SA_MODELS_BY_SERVICE_TYPE[enum.ServiceType.SEQ][
                model_class
            ]
            if model_class == model.Sample:
                id_field = sa_model_class.id  # type: ignore[attr-defined]
            else:
                id_field = sa_model_class.sample_id  # type: ignore[attr-defined]
            conditions = []
            if modified_since is not None:
                conditions.append(sa_model_class.modified_at >= modified_since)  # type: ignore[attr-defined]
            if modified_until is not None:
                conditions.append(sa_model_class.modified_at < modified_until)  # type: ignore[attr-defined]
            stmt = sa.select(id_field).where(*conditions)
            modified_sample_ids.update(row[0] for row in uow.session.execute(stmt))
        return sorted(modified_sample_ids)

    def get_full_samples_by_sample_ids(
        self,
        sample_ids: list[UUID],
    ) -> list[model.FullSample]:
        """Construct complete sample aggregates from SQL-backed linked records."""
        if not sample_ids:
            return []

        # Initialize some
        sample_id_set = set(sample_ids)
        model_classes = cast(
            list[type[model.Model]],
            [model.Sample, model.SampleIdentifier]
            + model.FullSample.DATA_CLASSES
            + model.FullSample.IDENTIFIER_CLASSES,
        )
        db: dict[type[model.Model], dict[UUID, list[model.Model]]] = {
            model_class: {sample_id: [] for sample_id in sample_ids}
            for model_class in model_classes
        }

        # Retrieve all data and create FullSamples
        with self.uow() as uow:
            assert isinstance(uow, SAUnitOfWork)
            # Retrieve all data per sample
            for model_class in model_classes:
                sa_model_class = sa_model.SA_MODELS_BY_SERVICE_TYPE[
                    enum.ServiceType.SEQ
                ][model_class]
                if model_class == model.Sample:
                    id_field_name = "id"
                elif model_class in model.FullSample.DATA_CLASSES:
                    id_field_name = "sample_id"
                else:
                    id_field_name = "internal_id"
                id_field = getattr(sa_model_class, id_field_name)  # type: ignore[attr-defined]
                stmt: sa.Select = sa.select(sa_model_class).where(
                    id_field.in_(sample_id_set)
                )
                mapper = self.get_mapper(model_class)
                objs_by_sample = db[model_class]
                for row in uow.session.execute(stmt):
                    obj = cast(model.Model, mapper.load(row[0]))
                    sample_id = cast(UUID, getattr(obj, id_field_name))
                    objs_by_sample[sample_id].append(obj)
                if model_class == model.Sample:
                    invalid_ids = [x for x in sample_ids if not objs_by_sample[x]]
                    invalid_ids_str = ", ".join(str(x) for x in invalid_ids)
                    if invalid_ids:
                        raise exc.InvalidIdsError(
                            "eca0e66d",
                            f"Invalid sample IDs: {invalid_ids_str}",
                            ids=invalid_ids,
                        )

            # Create FullSamples
            class_field_map = (
                model.FullSample.DATA_CLASS_FIELD_MAP
                | model.FullSample.IDENTIFIER_FIELD_MAP
                | {model.SampleIdentifier: "sample_identifiers"}
            )
            full_samples: list[model.FullSample] = []
            for sample_id in sample_ids:
                samples = db[model.Sample][sample_id]
                if not samples:
                    continue
                sample = cast(model.Sample, samples[0])
                full_sample_kwargs = {}
                for model_class, field_name in class_field_map.items():
                    full_sample_kwargs[field_name] = db[model_class][sample_id]
                full_samples.append(
                    model.FullSample(
                        id=sample_id,
                        sample=sample,
                        **full_sample_kwargs,  # type: ignore[arg-type]
                    )
                )

            return full_samples

    def retrieve_seq_fasta(
        self,
        uow: BaseUnitOfWork,
        seq_ids: list[UUID],
        retrieve_ref_seqs: Callable[[BaseUnitOfWork, list[UUID]], dict[UUID, str]]
        | None = None,
    ) -> Iterable[tuple[UUID, list[tuple[UUID, str]]]]:
        """Yield requested sequences and their DNA contigs for FASTA generation.

        Args:
            uow: Unit of work used for the persistence operation.
            seq_ids: Sequence identifiers to retrieve.
            retrieve_ref_seqs: Resolves references needed by the requested sequences.

        Returns:
            Sequence identifiers paired with contig identifiers and DNA strings.

        Raises:
            InitializationServiceError: A contig does not use a DNA format.
            ValueError: A required reference resolver or valid reference is missing.
        """
        self.raise_on_duplicate_ids(seq_ids)
        assert isinstance(uow, SAUnitOfWork)
        mapper = self.get_mapper(model.Seq)
        stmt = sa.select(sa_model.Seq).where(sa_model.Seq.id.in_(seq_ids))
        result = uow.session.execute(stmt)
        for row in result:
            seq: model.Seq = mapper.load(row[0])  # type: ignore[assignment]
            assert seq.id is not None
            yield (
                seq.id,
                self.decode_fasta_contigs(uow, seq, retrieve_ref_seqs, "6672c6dd"),
            )

    def retrieve_similar_profiles(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
        profile_ids: list[UUID],
        max_distance: float,
        **kwargs: Any,
    ) -> list[UUID]:
        """Return profile IDs connected by stored distances within the threshold."""
        if not profile_ids:
            return []
        assert isinstance(uow, SAUnitOfWork)
        seq_distance_model: Any = sa_model.SeqDistance
        stmt = sa.select(
            seq_distance_model.id,
            seq_distance_model.format,
            seq_distance_model.content,
            seq_distance_model.content2,
        ).where(seq_distance_model.protocol_id == protocol_id)
        if uow.session.get_bind().dialect.name == "mssql":
            col_type = sa_model.SeqDistance.__table__.c["seq_profile_id"].type
            temp_table = self.create_unique_values_temp_table(
                uow.session,
                sa_model.SeqDistance.metadata,
                "seq_profile_id",
                col_type,
                profile_ids,
            )
            stmt = stmt.join(
                temp_table,
                seq_distance_model.seq_profile_id == temp_table.c.seq_profile_id,
            )
        else:
            stmt = stmt.where(seq_distance_model.seq_profile_id.in_(profile_ids))
        result_iterator = uow.session.execute(stmt)
        matching_profile_ids: set[UUID] = set()
        for row in result_iterator:
            distance_format: enum.SeqDistanceFormat = row[1]
            distances: str = row[2]
            distances2: str | None = row[3]
            BaseSeqRepository._get_matching_profiles_for_distance_dict_format(
                max_distance,
                matching_profile_ids,
                distance_format,
                distances,
                distances2=distances2,
            )

        return list(matching_profile_ids - set(profile_ids))

    def iter_seq_distances(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
        profile_ids: list[UUID] | None = None,
    ) -> Iterable[model.SeqDistance]:
        """Yield distance records for a protocol, optionally limited to profile IDs."""
        assert isinstance(uow, SAUnitOfWork)
        stmt = sa.select(sa_model.SeqDistance).where(
            sa_model.SeqDistance.protocol_id == protocol_id
        )
        if profile_ids is not None:
            if not profile_ids:
                return  # IN() with empty list is invalid SQL Server syntax
            if uow.session.get_bind().dialect.name == "mssql":
                col_type = sa_model.SeqDistance.__table__.c["seq_profile_id"].type
                temp_table = self.create_unique_values_temp_table(
                    uow.session,
                    sa_model.SeqDistance.metadata,
                    "seq_profile_id",
                    col_type,
                    profile_ids,
                )
                stmt = stmt.join(
                    temp_table,
                    sa_model.SeqDistance.seq_profile_id == temp_table.c.seq_profile_id,
                )
            else:
                stmt = stmt.where(sa_model.SeqDistance.seq_profile_id.in_(profile_ids))
        mapper = self.get_mapper(model.SeqDistance)
        result_iterator = uow.session.execute(stmt)
        for row in result_iterator:
            sa_seq_distance: sa_model.SeqDistance = row[0]
            seq_distance: model.SeqDistance = mapper.load(sa_seq_distance)  # type: ignore[assignment]
            yield seq_distance

    def iter_seq_distance_profile_ids(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
    ) -> Iterable[UUID]:
        """Yield unique profile IDs that have distance records for a protocol."""
        stmt = (
            sa.select(sa_model.SeqDistance.seq_profile_id)
            .distinct()
            .where(sa_model.SeqDistance.protocol_id == protocol_id)
        )
        assert isinstance(uow, SAUnitOfWork)
        for row in uow.session.execute(stmt):
            yield row[0]

    def get_max_seq_distance_modified_at(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
    ) -> datetime | None:
        """Return the latest modification time among a protocol's distance records."""
        stmt = sa.select(sa.func.max(sa_model.SeqDistance.modified_at)).where(
            sa_model.SeqDistance.protocol_id == protocol_id
        )
        assert isinstance(uow, SAUnitOfWork)
        return uow.session.execute(stmt).scalar()

    def update_some_seq_distance_content(
        self,
        uow: BaseUnitOfWork,
        user_id: UUID | None,
        objs: list[model.SeqDistance],
    ) -> None:
        """Batch-update distance content and modification metadata through SQL Core."""
        if not objs:
            return
        assert isinstance(uow, SAUnitOfWork)
        # Single Core executemany: one UPDATE per row via the DBAPI batch,
        # avoiding the ORM read-then-flush overhead of UPDATE_SOME.
        # modified_at must be set explicitly here because the ORM onupdate
        # hook does not fire for Core UPDATE statements.
        # Use the Core Table (not the ORM class) to issue a plain executemany
        # UPDATE, bypassing SQLAlchemy 2.x's ORM bulk-update-by-PK pathway
        # which requires session-tracked objects.
        # Explicit type_= on bindparams ensures UUIDType.process_bind_param is
        # applied — without it, UUID objects are stored as plain strings which
        # breaks UUIDType(binary=True) on read-back.
        tbl = sa_model.SeqDistance.__table__
        stmt = (
            tbl.update()
            .where(tbl.c.id == sa.bindparam("b_id", type_=tbl.c.id.type))
            .values(
                content=sa.bindparam("b_content"),
                # Pass modified_by as raw bytes: UUIDType.process_bind_param is
                # not reliably invoked for bindparams in Core executemany, so
                # pre-convert here to guarantee binary storage on SQLite/mssql.
                modified_by=sa.bindparam("b_modified_by"),
                modified_at=ServerUtcCurrentTime(),
            )
        )
        uow.session.execute(
            stmt,
            [
                {
                    "b_id": x.id,
                    "b_content": x.content,
                    "b_modified_by": user_id.bytes if user_id is not None else None,
                }
                for x in objs
            ],
        )

    def get_profiles_without_seq_distance(
        self,
        uow: BaseUnitOfWork,
        distance_protocol_id: UUID,
        seq_profile_protocol_ids: list[UUID],
        limit: int | None = None,
    ) -> list[model.SeqProfile]:
        """Return profiles missing a distance record for the given distance protocol."""
        if not seq_profile_protocol_ids:
            return []
        assert isinstance(uow, SAUnitOfWork)
        # Correlated NOT EXISTS: avoids materialising the full profile list
        # or the full distance-profile-id set in Python — the DB engine
        # resolves the set difference directly.
        not_exists = ~sa.exists(
            sa.select(sa.literal(1))
            .where(sa_model.SeqDistance.seq_profile_id == sa_model.SeqProfile.id)
            .where(sa_model.SeqDistance.protocol_id == distance_protocol_id)
        )
        stmt = sa.select(sa_model.SeqProfile).where(not_exists)
        if uow.session.get_bind().dialect.name == "mssql":
            # IN() on uniqueidentifier FK columns raises ODBC 07002 regardless
            # of list size — use a temp-table JOIN instead.
            col_type = sa_model.SeqProfile.__table__.c["protocol_id"].type
            temp_table = self.create_unique_values_temp_table(
                uow.session,
                sa_model.SeqProfile.metadata,
                "protocol_id",
                col_type,
                seq_profile_protocol_ids,
            )
            stmt = stmt.join(
                temp_table,
                sa_model.SeqProfile.protocol_id == temp_table.c.protocol_id,
            )
        else:
            stmt = stmt.where(
                sa_model.SeqProfile.protocol_id.in_(seq_profile_protocol_ids)
            )
        if limit is not None:
            stmt = stmt.limit(limit)
        mapper = self.get_mapper(model.SeqProfile)
        result: list[model.SeqProfile] = []
        for row in uow.session.execute(stmt):
            result.append(mapper.load(row[0]))  # type: ignore[arg-type]
        return result

    def get_profiles_by_protocol_ids(
        self,
        uow: BaseUnitOfWork,
        protocol_ids: list[UUID],
    ) -> list[model.SeqProfile]:
        """Return profiles linked to one of the supplied profiling protocols."""
        if not protocol_ids:
            return []
        assert isinstance(uow, SAUnitOfWork)
        stmt = sa.select(sa_model.SeqProfile)
        if uow.session.get_bind().dialect.name == "mssql":
            col_type = sa_model.SeqProfile.__table__.c["protocol_id"].type
            temp_table = self.create_unique_values_temp_table(
                uow.session,
                sa_model.SeqProfile.metadata,
                "protocol_id",
                col_type,
                protocol_ids,
            )
            stmt = stmt.join(
                temp_table,
                sa_model.SeqProfile.protocol_id == temp_table.c.protocol_id,
            )
        else:
            stmt = stmt.where(sa_model.SeqProfile.protocol_id.in_(protocol_ids))
        mapper = self.get_mapper(model.SeqProfile)
        result: list[model.SeqProfile] = []
        for row in uow.session.execute(stmt):
            result.append(mapper.load(row[0]))  # type: ignore[arg-type]
        return result

    def filter_seq_profiles_by_quality(
        self,
        uow: BaseUnitOfWork,
        seq_profile_ids: list[UUID],
        allowed_qc_results: AbstractSet[
            enum.QualityControlResult
        ] = enum.QualityControlResultSet.USABLE.value,
    ) -> list[UUID]:
        """Return requested profile IDs whose quality result is allowed."""
        if not seq_profile_ids or not allowed_qc_results:
            return []
        # qc_result is a denormalized, cached copy of the effective quality result
        # (qc_result_human when not PENDING, else qc_result_machine) that is only
        # refreshed on create, not on update. Resolve the effective result directly
        # from qc_result_machine/qc_result_human here instead, so a quality result
        # updated after creation (e.g. a manual review added later) is still
        # honored.
        effective_qc_result = sa.case(
            (
                sa_model.SeqProfile.qc_result_human
                != enum.QualityControlResult.PENDING,
                sa_model.SeqProfile.qc_result_human,
            ),
            else_=sa_model.SeqProfile.qc_result_machine,
        )
        stmt = sa.select(sa_model.SeqProfile.id).where(
            (sa_model.SeqProfile.id.in_(seq_profile_ids))
            & effective_qc_result.in_(allowed_qc_results)
        )
        assert isinstance(uow, SAUnitOfWork)
        retval: list[UUID] = uow.session.execute(stmt).scalars().all()  # type: ignore[assignment]
        return retval

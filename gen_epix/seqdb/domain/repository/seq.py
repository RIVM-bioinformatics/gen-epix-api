"""Define seqdb domain interfaces and policies for domain.repository.seq."""

import abc
import json
from collections.abc import Callable, Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any
from uuid import UUID

from gen_epix.fastapp import BaseRepository, exc
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.seqdb.domain import enum, model


class BaseSeqRepository(BaseRepository):
    # Pylint flags abstract repository contracts duplicated across independent interfaces.
    # pylint: disable=duplicate-code
    """Encapsulates backend-independent persistence for seqdb sequence data."""

    @abc.abstractmethod
    def read_ref_seqs(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> list[model.RefSeq]:
        """Read all requested references in the active unit of work.

        Args:
            uow: Active persistence unit of work.
            ref_seq_ids: Reference IDs to read.

        Returns:
            References in the requested order.

        Raises:
            InvalidIdsError: A requested reference does not exist.
            NotImplementedError: A concrete repository has not implemented the read.
        """
        raise NotImplementedError()

    def read_ref_seq_dependencies(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> dict[UUID, model.RefSeq]:
        """Read references and all their transitive dependencies without decoding.

        Args:
            uow: Active persistence unit of work.
            ref_seq_ids: IDs of references whose dependency chains to read.

        Returns:
            References keyed by ID, including all dependencies.

        Raises:
            ValueError: A requested reference or dependency does not exist.
        """
        return self._read_ref_seq_dependencies(uow, ref_seq_ids)

    def resolve_ref_seqs(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> dict[UUID, str]:
        """Resolve and validate reference sequences, including reference chains.

        Args:
            uow: Active persistence unit of work.
            ref_seq_ids: IDs of references required by the caller.

        Returns:
            Nucleotide sequences keyed by ID, including any dependencies.

        Raises:
            ValueError: If reference content is invalid or dependencies are cyclic.
            InvalidIdsError: A requested reference or dependency does not exist.
        """
        references = self._read_ref_seq_dependencies(uow, ref_seq_ids)
        return self._resolve_ref_seq_content(references)

    def _read_ref_seq_dependencies(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> dict[UUID, model.RefSeq]:
        """Load the requested references and all references they depend on."""
        pending = set(ref_seq_ids)
        references: dict[UUID, model.RefSeq] = {}
        while pending:
            fetched = self.read_ref_seqs(uow, sorted(pending))
            fetched_ids = {ref_seq.id for ref_seq in fetched}
            if fetched_ids != pending:
                raise ValueError(
                    f"Reference sequences not found: {pending - fetched_ids}"
                )
            pending = set()
            for ref_seq in fetched:
                assert ref_seq.id is not None
                references[ref_seq.id] = ref_seq
                dependency = ref_seq.get_ref_seq_id()
                if dependency is not None and dependency not in references:
                    pending.add(dependency)
            pending.difference_update(references)

        return references

    @staticmethod
    def _resolve_ref_seq_content(
        references: dict[UUID, model.RefSeq],
    ) -> dict[UUID, str]:
        """Resolve references in dependency order and validate their identities."""
        resolved: dict[UUID, str] = {}
        while len(resolved) < len(references):
            progress = False
            for ref_seq_id, ref_seq in references.items():
                if ref_seq_id in resolved:
                    continue
                dependency = ref_seq.get_ref_seq_id()
                if dependency is not None and dependency not in resolved:
                    continue
                sequence = ref_seq.get_nucleotide_seq(
                    resolved[dependency] if dependency is not None else None
                )
                if (
                    len(sequence) != ref_seq.length
                    or model.BaseSeq.get_seq_hash(sequence) != ref_seq_id
                ):
                    raise ValueError(f"Reference sequence {ref_seq_id} is inconsistent")
                resolved[ref_seq_id] = sequence
                progress = True
            if not progress:
                raise ValueError("Reference sequence dependencies contain a cycle")
        return resolved

    def decode_fasta_contigs(
        self,
        uow: BaseUnitOfWork,
        seq: model.Seq,
        retrieve_ref_seqs: Callable[[BaseUnitOfWork, list[UUID]], dict[UUID, str]]
        | None,
        unsupported_format_code: str,
    ) -> list[tuple[UUID, str]]:
        """Decode contigs for FASTA using their resolved reference sequences.

        Args:
            uow: Active persistence unit of work.
            seq: Sequence whose contigs are to be decoded.
            retrieve_ref_seqs: Resolves all requested references and dependencies.
            unsupported_format_code: Error code to use for unsupported contig formats.

        Returns:
            Contig IDs and their decoded nucleotide sequences, in order.

        Raises:
            InitializationServiceError: A contig format cannot be exported.
            ValueError: A required resolver or valid reference is missing.
            InvalidIdsError: A reference or dependency does not exist.
        """
        ref_ids = seq.get_ref_seq_ids()
        references: dict[UUID, str] = {}
        if ref_ids:
            if retrieve_ref_seqs is None:
                raise ValueError("Reference sequence resolver is required")
            references = retrieve_ref_seqs(uow, sorted(ref_ids))

        contigs: list[tuple[UUID, str]] = []
        for contig in seq.contigs:
            if contig.seq_format not in (
                enum.SeqFormatSet.REF_FREE.value | enum.SeqFormatSet.REF_BASED.value
            ):
                raise exc.InitializationServiceError(
                    unsupported_format_code,
                    f"FASTA export not supported for {contig.seq_format.value} format",
                )
            assert contig.id is not None
            ref_id = contig.get_ref_seq_id()
            contigs.append(
                (
                    contig.id,
                    contig.get_nucleotide_seq(
                        references[ref_id] if ref_id is not None else None
                    ),
                )
            )
        return contigs

    @abc.abstractmethod
    def retrieve_seq_fasta(
        self,
        uow: BaseUnitOfWork,
        seq_ids: list[UUID],
        retrieve_ref_seqs: Callable[[BaseUnitOfWork, list[UUID]], dict[UUID, str]]
        | None = None,
    ) -> Iterable[tuple[UUID, list[tuple[UUID, str]]]]:
        """Stream sequence and contig data for FASTA generation.

        Args:
            uow: Unit of work used for persistence access.
            seq_ids: Sequence identifiers to retrieve.
            retrieve_ref_seqs: Resolves references needed by the requested sequences.

        Returns:
            Sequence identifiers paired with their contig hashes and nucleotide strings.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def retrieve_similar_profiles(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
        profile_ids: list[UUID],
        max_distance: float,
        **kwargs: Any,
    ) -> list[UUID]:
        """Return profiles within a distance threshold of the supplied profiles.

        Args:
            uow: Unit of work used for persistence access.
            protocol_id: Distance protocol to query.
            profile_ids: Source profile identifiers.
            max_distance: Inclusive distance threshold.
            **kwargs: Backend-specific query options.

        Returns:
            Matching profile identifiers.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @staticmethod
    def _get_matching_profiles_for_distance_dict_format(
        max_distance: float,
        matching_profile_ids: set[UUID],
        distance_format: enum.SeqDistanceFormat,
        distances: str,
        distances2: str | None = None,
    ) -> None:
        """Add distance-map profiles no farther than the supplied threshold."""
        # Other distance formats may use the second content field.
        if distance_format == enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP:
            distance_dict = json.loads(distances)
            for profile_id, distance in distance_dict.items():
                if distance <= max_distance:
                    matching_profile_ids.add(UUID(profile_id))

    @abc.abstractmethod
    def iter_seq_distances(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
        profile_ids: list[UUID] | None = None,
    ) -> Iterable[model.SeqDistance]:
        """Iterate sequence-distance records for a protocol.

        Args:
            uow: Unit of work used for persistence access.
            protocol_id: Distance protocol to query.
            profile_ids: Optional profile IDs to limit yielded records.

        Returns:
            Matching sequence-distance records.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def iter_seq_distance_profile_ids(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
    ) -> Iterable[UUID]:
        """Yield profile identifiers having distance records for a protocol.

        Args:
            uow: Unit of work used for persistence access.
            protocol_id: Distance protocol to query.

        Returns:
            Unique profile identifiers with stored distances.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def get_max_seq_distance_modified_at(
        self,
        uow: BaseUnitOfWork,
        protocol_id: UUID,
    ) -> datetime | None:
        """Return the latest distance-record modification time for a protocol.

        Args:
            uow: Unit of work used for persistence access.
            protocol_id: Distance protocol to query.

        Returns:
            Latest modification time, or ``None`` when no records exist.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def get_profiles_by_protocol_ids(
        self,
        uow: BaseUnitOfWork,
        protocol_ids: list[UUID],
    ) -> list[model.SeqProfile]:
        """Return profiles linked to any supplied profiling protocol.

        Args:
            uow: Unit of work used for persistence access.
            protocol_ids: Profiling protocol identifiers.

        Returns:
            Matching sequence profiles.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def get_profiles_without_seq_distance(
        self,
        uow: BaseUnitOfWork,
        distance_protocol_id: UUID,
        seq_profile_protocol_ids: list[UUID],
        limit: int | None = None,
    ) -> list[model.SeqProfile]:
        """Return profiles lacking a record for a distance protocol.

        Args:
            uow: Unit of work used for persistence access.
            distance_protocol_id: Distance protocol whose records must be absent.
            seq_profile_protocol_ids: Profiling protocols to search.
            limit: Maximum number of profiles to return.

        Returns:
            Profiles without a stored distance record.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def get_sample_ids_modified_in_range(
        self,
        uow: BaseUnitOfWork,
        modified_since: datetime | None = None,
        modified_until: datetime | None = None,
    ) -> list[UUID]:
        """Return samples modified directly or through linked data in a time range.

        Args:
            uow: Unit of work used for persistence access.
            modified_since: Inclusive modification-time lower bound.
            modified_until: Exclusive modification-time upper bound.

        Returns:
            Matching sample identifiers.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def get_full_samples_by_sample_ids(
        self,
        sample_ids: list[UUID],
    ) -> list[model.FullSample]:
        """Construct complete sample aggregates for the supplied identifiers.

        Args:
            sample_ids: Samples to retrieve with their linked data.

        Returns:
            Complete sample aggregates.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def update_some_seq_distance_content(
        self,
        uow: BaseUnitOfWork,
        user_id: UUID | None,
        objs: list[model.SeqDistance],
    ) -> None:
        """Update only the content field of SeqDistance records in bulk.

        Exists as a domain-specific method rather than relying on the
        framework's UPDATE_SOME because UPDATE_SOME issues one ORM flush
        per row (474 round trips for a typical production call). This
        method issues a single Core executemany statement instead.

        Option B — modifying the framework's update_some to use bulk
        updates — was deliberately not chosen: update_some does a
        read-then-write cycle (fetch ORM rows → apply mapper → flush)
        that handles modified_at via onupdate and modified_by via the
        mapper. A bulk Core UPDATE bypasses both, so it cannot be a
        transparent drop-in without risking silent side-effect omissions
        for other callers across all four services.

        Args:
            uow: Unit of work used for persistence access.
            user_id: User to record as the modifier, when applicable.
            objs: Distance records whose content is updated.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def filter_seq_profiles_by_quality(
        self,
        uow: BaseUnitOfWork,
        seq_profile_ids: list[UUID],
        allowed_qc_results: AbstractSet[
            enum.QualityControlResult
        ] = enum.QualityControlResultSet.USABLE.value,
    ) -> list[UUID]:
        """Return profile IDs whose quality result is in the allowed set.

        Args:
            uow: Unit of work used for persistence access.
            seq_profile_ids: Profiles to filter.
            allowed_qc_results: Quality results considered usable.

        Returns:
            Profile IDs with an allowed quality result.

        Raises:
            NotImplementedError: Always, until a concrete repository implements it.
        """
        raise NotImplementedError()

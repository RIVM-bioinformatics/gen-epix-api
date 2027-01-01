"""Implement seqdb sequence service behavior for services.seq.service."""

import datetime
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from gen_epix.commondb.services.traceback import TracebackHandler
from gen_epix.fastapp import BaseUnitOfWork, CrudCommand
from gen_epix.fastapp.domain import Link
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.repository import BaseSeqRepository
from gen_epix.seqdb.domain.service import BaseSeqService
from gen_epix.seqdb.services.seq.calculate_phylogenetic_tree import (
    seq_service_calculate_phylogenetic_tree,
)
from gen_epix.seqdb.services.seq.calculate_seq_distance import (
    seq_service_calculate_seq_distances_for_new_profiles,
    seq_service_retrieve_seq_distance_last_modified,
    seq_service_update_seq_distances,
)
from gen_epix.seqdb.services.seq.convert_seq_format import (
    seq_service_convert_seq_format,
)
from gen_epix.seqdb.services.seq.crud_allele import seq_service_crud_allele
from gen_epix.seqdb.services.seq.crud_ast_measurement import (
    seq_service_crud_ast_measurement,
)
from gen_epix.seqdb.services.seq.crud_ast_prediction import (
    seq_service_crud_ast_prediction,
)
from gen_epix.seqdb.services.seq.crud_locus import seq_service_crud_locus
from gen_epix.seqdb.services.seq.crud_locus_code_map import (
    seq_service_crud_locus_code_map,
)
from gen_epix.seqdb.services.seq.crud_locus_set import seq_service_crud_locus_set
from gen_epix.seqdb.services.seq.crud_pcr_measurement import (
    seq_service_crud_pcr_measurement,
)
from gen_epix.seqdb.services.seq.crud_protocol import seq_service_crud_protocol
from gen_epix.seqdb.services.seq.crud_protocol_set import seq_service_crud_protocol_set
from gen_epix.seqdb.services.seq.crud_protocol_set_member import (
    seq_service_crud_protocol_set_member,
)
from gen_epix.seqdb.services.seq.crud_read_set import seq_service_crud_read_set
from gen_epix.seqdb.services.seq.crud_read_set_identifier import (
    seq_service_crud_read_set_identifier,
)
from gen_epix.seqdb.services.seq.crud_ref_allele import seq_service_crud_ref_allele
from gen_epix.seqdb.services.seq.crud_ref_seq import seq_service_crud_ref_seq
from gen_epix.seqdb.services.seq.crud_sample import seq_service_crud_sample
from gen_epix.seqdb.services.seq.crud_sample_data_collection_link import (
    seq_service_crud_sample_data_collection_link,
)
from gen_epix.seqdb.services.seq.crud_sample_identifier import (
    seq_service_crud_sample_identifier,
)
from gen_epix.seqdb.services.seq.crud_seq import seq_service_crud_seq
from gen_epix.seqdb.services.seq.crud_seq_category import seq_service_crud_seq_category
from gen_epix.seqdb.services.seq.crud_seq_category_set import (
    seq_service_crud_seq_category_set,
)
from gen_epix.seqdb.services.seq.crud_seq_classification import (
    seq_service_crud_seq_classification,
)
from gen_epix.seqdb.services.seq.crud_seq_distance import seq_service_crud_seq_distance
from gen_epix.seqdb.services.seq.crud_seq_identifier import (
    seq_service_crud_seq_identifier,
)
from gen_epix.seqdb.services.seq.crud_seq_profile import (
    seq_service_crud_seq_profile,
)
from gen_epix.seqdb.services.seq.crud_seq_profile_identifier import (
    seq_service_crud_seq_profile_identifier,
)
from gen_epix.seqdb.services.seq.crud_seq_taxonomy import seq_service_crud_seq_taxonomy
from gen_epix.seqdb.services.seq.crud_taxon import seq_service_crud_taxon
from gen_epix.seqdb.services.seq.crud_taxon_set import seq_service_crud_taxon_set
from gen_epix.seqdb.services.seq.crud_taxon_set_member import (
    seq_service_crud_taxon_set_member,
)
from gen_epix.seqdb.services.seq.crud_tree_algorithm import (
    seq_service_crud_tree_algorithm,
)
from gen_epix.seqdb.services.seq.crud_tree_algorithm_class import (
    seq_service_crud_tree_algorithm_class,
)
from gen_epix.seqdb.services.seq.retrieve_best import (
    seq_service_retrieve_best_seq_classification_per_sample,
    seq_service_retrieve_best_seq_per_sample,
    seq_service_retrieve_best_seq_profile_per_sample,
)
from gen_epix.seqdb.services.seq.retrieve_sample import (
    seq_service_retrieve_sample_identifiers_by_id,
    seq_service_retrieve_samples_by_id,
    seq_service_retrieve_samples_by_query,
)
from gen_epix.seqdb.services.seq.retrieve_seq_distances_by_seq_profiles import (
    seq_service_retrieve_seq_distances_by_seq_profiles,
)
from gen_epix.seqdb.services.seq.upload import seq_service_upload_samples


class SeqService(BaseSeqService):
    """Encapsulates seqdb commands through specialized service operations.

    CRUD updates keep the stored trace fields of samples.
    """

    def crud_repository(
        self,
        uow: BaseUnitOfWork,
        cmd: CrudCommand,
        links: dict[int, Link] | None = None,
    ) -> Any:
        """Validate sequence references and keep stored sample traces before CRUD.

        Reference-based sequence content is decoded and validated in the same
        transaction before it is stored. Sample trace preservation is handled by
        `TracebackHandler.keep_stored_traces`.
        """
        if isinstance(cmd, command.SampleCrudCommand):
            TracebackHandler.keep_stored_traces(
                self, uow, cmd, ["omopdb_specimen_trace", "casedb_case_trace"]
            )
        if cmd.is_write() and isinstance(
            cmd, (command.SeqCrudCommand, command.RefSeqCrudCommand)
        ):
            self._validate_sequence_references(uow, cmd)
        return super().crud_repository(uow, cmd, links=links)

    def _validate_sequence_references(
        self, uow: BaseUnitOfWork, cmd: CrudCommand
    ) -> None:
        """Validate reference-based content before a direct sequence write."""
        objects = cmd.get_objs()
        if objects is None:
            raise ValueError("Sequence write requires objects")
        local_refs = {
            obj.id: obj
            for obj in objects
            if isinstance(obj, model.RefSeq) and obj.id is not None
        }
        contigs = [
            contig
            for obj in objects
            if isinstance(obj, model.Seq)
            for contig in obj.contigs
            if contig.get_ref_seq_id() is not None
        ]
        dependent_refs = {
            ref_id: ref
            for ref_id, ref in local_refs.items()
            if ref.get_ref_seq_id() is not None
        }
        dependencies = {
            dependency
            for seq in [*dependent_refs.values(), *contigs]
            if (dependency := seq.get_ref_seq_id()) is not None
        }
        if not dependencies:
            return

        self._validate_reference_dependency_graph(uow, dependencies, local_refs)

        external_ids = dependencies - local_refs.keys()
        references = self.retrieve_ref_seqs(uow, sorted(external_ids))
        for ref_id in dependencies & local_refs.keys():
            ref = local_refs[ref_id]
            if ref.seq_format in enum.SeqFormatSet.REF_FREE.value:
                references[ref_id] = ref.get_nucleotide_seq()

        while dependent_refs:
            ready = {
                ref_id: ref
                for ref_id, ref in dependent_refs.items()
                if ref.get_ref_seq_id() in references
            }
            if not ready:
                raise ValueError("Reference sequence dependencies cannot be resolved")
            for ref_id, ref in ready.items():
                dependency = ref.get_ref_seq_id()
                assert dependency is not None
                references[ref_id] = ref.get_nucleotide_seq(references[dependency])
                del dependent_refs[ref_id]

        if dependencies - references.keys():
            raise ValueError("Reference sequence dependencies cannot be resolved")
        for contig in contigs:
            dependency = contig.get_ref_seq_id()
            assert dependency is not None
            contig.get_nucleotide_seq(references[dependency])

    def _validate_reference_dependency_graph(
        self,
        uow: BaseUnitOfWork,
        dependency_ids: set[UUID],
        local_refs: dict[UUID, model.RefSeq],
    ) -> None:
        """Reject cycles in the reference graph formed by the proposed write."""
        external_ids = dependency_ids - local_refs.keys()
        references = (
            self.repository.read_ref_seq_dependencies(uow, sorted(external_ids))
            if external_ids
            else {}
        )
        references.update(local_refs)

        reachable_references: dict[UUID, model.RefSeq] = {}
        pending_ids = list(dependency_ids)
        while pending_ids:
            ref_id = pending_ids.pop()
            if ref_id in reachable_references:
                continue
            ref_seq = references.get(ref_id)
            if ref_seq is None:
                raise ValueError("Reference sequence dependencies cannot be resolved")
            reachable_references[ref_id] = ref_seq
            dependency_id = ref_seq.get_ref_seq_id()
            if dependency_id is not None:
                pending_ids.append(dependency_id)

        unresolved_ids = set(reachable_references)
        while unresolved_ids:
            ready_ids = {
                ref_id
                for ref_id in unresolved_ids
                if (dependency_id := reachable_references[ref_id].get_ref_seq_id())
                is None
                or dependency_id not in unresolved_ids
            }
            if not ready_ids:
                raise ValueError("Reference sequence dependencies contain a cycle")
            unresolved_ids.difference_update(ready_ids)

    def upload_samples(
        self,
        cmd: command.UploadSamplesCommand,
    ) -> model.SampleBatchUploadResult:
        """Delegate a sample-upload command to the upload operation."""
        return seq_service_upload_samples(self, cmd)

    def calculate_phylogenetic_tree(
        self, cmd: command.CalculatePhylogeneticTreeCommand
    ) -> model.PhylogeneticTree | None:
        """Delegate a phylogenetic-tree command to the tree operation."""
        return seq_service_calculate_phylogenetic_tree(self, cmd)

    def retrieve_samples_by_id(
        self, cmd: command.RetrieveSamplesByIdCommand
    ) -> list[model.FullSample]:
        """Delegate complete sample retrieval to the sample operation."""
        return seq_service_retrieve_samples_by_id(self, cmd)

    def retrieve_sample_identifiers_by_id(
        self, cmd: command.RetrieveSampleIdentifiersByIdCommand
    ) -> list[model.SampleIdentifier]:
        """Delegate sample-identifier retrieval to the sample operation."""
        return seq_service_retrieve_sample_identifiers_by_id(self, cmd)

    def retrieve_samples_by_query(
        self,
        cmd: command.RetrieveSamplesByQueryCommand,
    ) -> model.SampleQueryResult:
        """Delegate sample-query retrieval to the sample operation."""
        return seq_service_retrieve_samples_by_query(self, cmd)

    def retrieve_seq_distances_by_seq_profiles(
        self,
        cmd: command.RetrieveSeqDistancesBySeqProfilesCommand,
    ) -> list[model.FilteredSeqDistance]:
        """Delegate sequence-distance retrieval to the distance operation."""
        return seq_service_retrieve_seq_distances_by_seq_profiles(self, cmd)

    def retrieve_ref_seqs(
        self, uow: BaseUnitOfWork, ref_seq_ids: list[UUID]
    ) -> dict[UUID, str]:
        """Read and decode references and their dependencies in this transaction."""
        return self.repository.resolve_ref_seqs(uow, ref_seq_ids)

    def retrieve_seq_fasta(self, cmd: command.RetrieveSeqFastaCommand) -> Iterable[str]:
        """Stream repository contigs as wrapped or unwrapped FASTA records."""
        wrap = cmd.wrap
        self.repository: BaseSeqRepository
        with self.repository.uow() as uow:
            for seq_id, contigs in self.repository.retrieve_seq_fasta(
                uow, cmd.seq_ids, self.retrieve_ref_seqs
            ):
                for contig_seq_hash, raw_seq in contigs:
                    header = f">{seq_id}:{contig_seq_hash}\n"
                    if wrap == 0:
                        yield f"{header}{raw_seq}\n"
                        continue
                    seq_length = len(raw_seq)
                    n_chunks = (seq_length // wrap) + (seq_length % wrap > 0)
                    yield (
                        header
                        + "\n".join(
                            raw_seq[i * wrap : min((i + 1) * wrap, seq_length)]
                            for i in range(n_chunks)
                        )
                        + "\n"
                    )

    def convert_seq_format(self, cmd: command.ConvertSeqFormatCommand) -> list[UUID]:
        """Delegate stored sequence representation conversion."""
        return seq_service_convert_seq_format(self, cmd)

    def retrieve_similar_profiles(
        self,
        cmd: command.RetrieveSimilarProfilesCommand,
    ) -> list[UUID]:
        """Return profiles similar to the supplied profiles within the command limit."""
        # Special case: zero query profile ids
        if not cmd.profile_ids:
            return []
        # Use dedicated repository method to retrieve similar profiles, which allows for more efficient retrieval of distances and distance formats
        with self.repository.uow() as uow:
            similar_profile_ids: list[UUID] = self.repository.retrieve_similar_profiles(
                uow,
                cmd.protocol_id,
                cmd.profile_ids,
                cmd.max_distance,
            )
        return similar_profile_ids

    def retrieve_seq_distance_last_modified(
        self,
        cmd: command.RetrieveSeqDistanceLastModifiedCommand,
    ) -> datetime.datetime | None:
        """Delegate distance modification-time retrieval to the distance operation."""
        return seq_service_retrieve_seq_distance_last_modified(self, cmd)

    def calculate_seq_distances_for_new_profiles(
        self,
        cmd: command.CalculateSeqDistancesForNewProfilesCommand,
    ) -> list[model.CalculateSeqDistancesEtlResult]:
        """Delegate missing-profile distance calculation to the distance operation."""
        return seq_service_calculate_seq_distances_for_new_profiles(self, cmd)

    def update_seq_distances(
        self,
        cmd: command.UpdateSeqDistancesCommand,
    ) -> list[model.CalculateSeqDistancesEtlResult]:
        """Delegate distance updates to the distance operation."""
        return seq_service_update_seq_distances(self, cmd)

    def retrieve_best_seq_per_sample(
        self,
        cmd: command.RetrieveBestSeqPerSampleCommand,
    ) -> dict[UUID, UUID]:
        """Delegate best-sequence selection per sample to the retrieval operation."""
        return seq_service_retrieve_best_seq_per_sample(self, cmd)

    def retrieve_best_seq_profile_per_sample(
        self,
        cmd: command.RetrieveBestSeqProfilePerSampleCommand,
    ) -> dict[UUID, UUID]:
        """Delegate best-profile selection per sample to the retrieval operation."""
        return seq_service_retrieve_best_seq_profile_per_sample(self, cmd)

    def retrieve_best_seq_classification_per_sample(
        self,
        cmd: command.RetrieveBestSeqClassificationPerSampleCommand,
    ) -> dict[UUID, UUID]:
        """Delegate best-classification selection to the retrieval operation."""
        return seq_service_retrieve_best_seq_classification_per_sample(self, cmd)

    def crud_protocol(
        self,
        cmd: command.ProtocolCrudCommand,
    ) -> (
        model.Protocol
        | list[model.Protocol]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate protocol CRUD to the protocol operation."""
        return seq_service_crud_protocol(self, cmd)

    def crud_protocol_set(
        self,
        cmd: command.ProtocolSetCrudCommand,
    ) -> (
        model.ProtocolSet
        | list[model.ProtocolSet]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate protocol-set CRUD to the protocol-set operation."""
        return seq_service_crud_protocol_set(self, cmd)

    def crud_protocol_set_member(
        self,
        cmd: command.ProtocolSetMemberCrudCommand,
    ) -> (
        model.ProtocolSetMember
        | list[model.ProtocolSetMember]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate protocol-set-member CRUD to the membership operation."""
        return seq_service_crud_protocol_set_member(self, cmd)

    def crud_allele(
        self,
        cmd: command.AlleleCrudCommand,
    ) -> (
        model.Allele | list[model.Allele] | UUID | list[UUID] | bool | list[bool] | None
    ):
        """Delegate allele CRUD to the allele operation."""
        return seq_service_crud_allele(self, cmd)

    def crud_ast_measurement(
        self,
        cmd: command.AstMeasurementCrudCommand,
    ) -> (
        model.AstMeasurement
        | list[model.AstMeasurement]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate AST-measurement CRUD to the measurement operation."""
        return seq_service_crud_ast_measurement(self, cmd)

    def crud_ast_prediction(
        self,
        cmd: command.AstPredictionCrudCommand,
    ) -> (
        model.AstPrediction
        | list[model.AstPrediction]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate AST-prediction CRUD to the prediction operation."""
        return seq_service_crud_ast_prediction(self, cmd)

    def crud_locus(
        self,
        cmd: command.LocusCrudCommand,
    ) -> model.Locus | list[model.Locus] | UUID | list[UUID] | bool | list[bool] | None:
        """Delegate locus CRUD to the locus operation."""
        return seq_service_crud_locus(self, cmd)

    def crud_locus_code_map(
        self,
        cmd: command.LocusCodeMapCrudCommand,
    ) -> (
        model.LocusCodeMap
        | list[model.LocusCodeMap]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate locus-code-map CRUD to the mapping operation."""
        return seq_service_crud_locus_code_map(self, cmd)

    def crud_seq_profile(
        self,
        cmd: command.SeqProfileCrudCommand,
    ) -> (
        model.SeqProfile
        | list[model.SeqProfile]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-profile CRUD to the profile operation."""
        return seq_service_crud_seq_profile(self, cmd)

    def crud_seq_profile_identifier(
        self,
        cmd: command.SeqProfileIdentifierCrudCommand,
    ) -> (
        model.SeqProfileIdentifier
        | list[model.SeqProfileIdentifier]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-profile-identifier CRUD to the identifier operation."""
        return seq_service_crud_seq_profile_identifier(self, cmd)

    def crud_locus_set(
        self,
        cmd: command.LocusSetCrudCommand,
    ) -> (
        model.LocusSet
        | list[model.LocusSet]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate locus-set CRUD to the locus-set operation."""
        return seq_service_crud_locus_set(self, cmd)

    def crud_pcr_measurement(
        self,
        cmd: command.PcrMeasurementCrudCommand,
    ) -> (
        model.PcrMeasurement
        | list[model.PcrMeasurement]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate PCR-measurement CRUD to the measurement operation."""
        return seq_service_crud_pcr_measurement(self, cmd)

    def crud_read_set(
        self,
        cmd: command.ReadSetCrudCommand,
    ) -> (
        model.ReadSet
        | list[model.ReadSet]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate read-set CRUD to the read-set operation."""
        return seq_service_crud_read_set(self, cmd)

    def crud_read_set_identifier(
        self,
        cmd: command.ReadSetIdentifierCrudCommand,
    ) -> (
        model.ReadSetIdentifier
        | list[model.ReadSetIdentifier]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate read-set-identifier CRUD to the identifier operation."""
        return seq_service_crud_read_set_identifier(self, cmd)

    def crud_ref_allele(
        self,
        cmd: command.RefAlleleCrudCommand,
    ) -> (
        model.RefAllele
        | list[model.RefAllele]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate reference-allele CRUD to the reference-allele operation."""
        return seq_service_crud_ref_allele(self, cmd)

    def crud_ref_seq(
        self,
        cmd: command.RefSeqCrudCommand,
    ) -> (
        model.RefSeq | list[model.RefSeq] | UUID | list[UUID] | bool | list[bool] | None
    ):
        """Delegate reference-sequence CRUD to the reference-sequence operation."""
        return seq_service_crud_ref_seq(self, cmd)

    def crud_sample(
        self,
        cmd: command.SampleCrudCommand,
    ) -> (
        model.Sample | list[model.Sample] | UUID | list[UUID] | bool | list[bool] | None
    ):
        """Delegate sample CRUD to the sample operation."""
        return seq_service_crud_sample(self, cmd)

    def crud_sample_data_collection_link(
        self,
        cmd: command.SampleDataCollectionLinkCrudCommand,
    ) -> (
        model.SampleDataCollectionLink
        | list[model.SampleDataCollectionLink]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sample-data-collection-link CRUD to the link operation."""
        return seq_service_crud_sample_data_collection_link(self, cmd)

    def crud_sample_identifier(
        self,
        cmd: command.SampleIdentifierCrudCommand,
    ) -> (
        model.SampleIdentifier
        | list[model.SampleIdentifier]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sample-identifier CRUD to the identifier operation."""
        return seq_service_crud_sample_identifier(self, cmd)

    def crud_seq(
        self,
        cmd: command.SeqCrudCommand,
    ) -> model.Seq | list[model.Seq] | UUID | list[UUID] | bool | list[bool] | None:
        """Delegate sequence CRUD to the sequence operation."""
        return seq_service_crud_seq(self, cmd)

    def crud_seq_category(
        self,
        cmd: command.SeqCategoryCrudCommand,
    ) -> (
        model.SeqCategory
        | list[model.SeqCategory]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-category CRUD to the category operation."""
        return seq_service_crud_seq_category(self, cmd)

    def crud_seq_category_set(
        self,
        cmd: command.SeqCategorySetCrudCommand,
    ) -> (
        model.SeqCategorySet
        | list[model.SeqCategorySet]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-category-set CRUD to the category-set operation."""
        return seq_service_crud_seq_category_set(self, cmd)

    def crud_seq_classification(
        self,
        cmd: command.SeqClassificationCrudCommand,
    ) -> (
        model.SeqClassification
        | list[model.SeqClassification]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-classification CRUD to the classification operation."""
        return seq_service_crud_seq_classification(self, cmd)

    def crud_seq_distance(
        self,
        cmd: command.SeqDistanceCrudCommand,
    ) -> (
        model.SeqDistance
        | list[model.SeqDistance]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-distance CRUD to the distance operation."""
        return seq_service_crud_seq_distance(self, cmd)

    def crud_seq_identifier(
        self,
        cmd: command.SeqIdentifierCrudCommand,
    ) -> (
        model.SeqIdentifier
        | list[model.SeqIdentifier]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-identifier CRUD to the identifier operation."""
        return seq_service_crud_seq_identifier(self, cmd)

    def crud_seq_taxonomy(
        self,
        cmd: command.SeqTaxonomyCrudCommand,
    ) -> (
        model.SeqTaxonomy
        | list[model.SeqTaxonomy]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate sequence-taxonomy CRUD to the taxonomy operation."""
        return seq_service_crud_seq_taxonomy(self, cmd)

    def crud_taxon(
        self,
        cmd: command.TaxonCrudCommand,
    ) -> model.Taxon | list[model.Taxon] | UUID | list[UUID] | bool | list[bool] | None:
        """Delegate taxon CRUD to the taxon operation."""
        return seq_service_crud_taxon(self, cmd)

    def crud_taxon_set(
        self,
        cmd: command.TaxonSetCrudCommand,
    ) -> (
        model.TaxonSet
        | list[model.TaxonSet]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate taxon-set CRUD to the taxon-set operation."""
        return seq_service_crud_taxon_set(self, cmd)

    def crud_taxon_set_member(
        self,
        cmd: command.TaxonSetMemberCrudCommand,
    ) -> (
        model.TaxonSetMember
        | list[model.TaxonSetMember]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate taxon-set-member CRUD to the membership operation."""
        return seq_service_crud_taxon_set_member(self, cmd)

    def crud_tree_algorithm(
        self,
        cmd: command.TreeAlgorithmCrudCommand,
    ) -> (
        model.TreeAlgorithm
        | list[model.TreeAlgorithm]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate tree-algorithm CRUD to the algorithm operation."""
        return seq_service_crud_tree_algorithm(self, cmd)

    def crud_tree_algorithm_class(
        self,
        cmd: command.TreeAlgorithmClassCrudCommand,
    ) -> (
        model.TreeAlgorithmClass
        | list[model.TreeAlgorithmClass]
        | UUID
        | list[UUID]
        | bool
        | list[bool]
        | None
    ):
        """Delegate tree-algorithm-class CRUD to the class operation."""
        return seq_service_crud_tree_algorithm_class(self, cmd)

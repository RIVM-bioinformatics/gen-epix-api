"""Coordinate casedb commands with a local or remote seqdb application."""

from collections.abc import Iterable
from typing import Any, ClassVar, Literal
from uuid import UUID

from gen_epix.casedb.domain import command, enum, model
from gen_epix.casedb.domain.service import BaseSeqdbService
from gen_epix.commondb.domain.enum import AppType
from gen_epix.fastapp import App, exc
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command as seqdb_command
from gen_epix.seqdb.domain import enum as seqdb_enum
from gen_epix.seqdb.domain import model as seqdb_model
from gen_epix.seqdb.domain.model import User as SeqdbUser
from gen_epix.seqdb.env import AppComposer as SeqdbAppComposer
from gen_epix.seqdb.env import NoAppComposer as SeqdbNoAppComposer
from gen_epix.seqdb.services.client import SeqdbClient


class SeqdbService(BaseSeqdbService):
    """Encapsulates casedb collaboration with a configured seqdb application.

    The base service registers casedb and seqdb command handlers. This service
    creates either an in-process seqdb application or an HTTP client and dispatches
    work under its functional seqdb user, translating results into casedb models
    where the two domains differ.

    Attributes:
        seqdb_app: Local seqdb application or remote command client.
        seqdb_user: Functional user attached to commands sent to seqdb.
    """

    COMMAND_MAP: ClassVar[dict[type[command.Command], type[command.Command]]] = {
        command.RetrievePhylogeneticTreeByProfilesCommand: seqdb_command.CalculatePhylogeneticTreeCommand,
        command.RetrieveSimilarCasesCommand: seqdb_command.RetrieveSimilarProfilesCommand,
    }
    TREE_ALGORITHM_MAP: ClassVar[
        dict[enum.TreeAlgorithmType, seqdb_enum.TreeAlgorithm]
    ] = {
        x: y
        for x in enum.TreeAlgorithmType
        for y in seqdb_enum.TreeAlgorithm
        if x.value == y.value
    }

    def __init__(
        self,
        app: App,
        seqdb_client_type: Literal["LOCAL", "REMOTE", "NONE"],
        **kwargs: Any,
    ) -> None:
        """Initialize command handlers and the configured seqdb collaborator.

        Args:
            app: Casedb application that owns this service.
            seqdb_client_type: Configuration value selecting local or remote seqdb.
            **kwargs: Service configuration, including local or remote app settings.

        Raises:
            InitializationServiceError: If the client type is not an uppercase
                supported setup value.
        """
        if seqdb_client_type not in ("LOCAL", "REMOTE", "NONE"):
            raise exc.InitializationServiceError(
                "075c7de2",
                "seqdb_client_type must be 'LOCAL', 'REMOTE', or 'NONE' in uppercase.",
            )
        local_client_props = kwargs.pop("local_client", {})
        remote_client_props = kwargs.pop("remote_client", {})
        no_client_props = kwargs.pop("no_client", {})
        super().__init__(app, **kwargs)
        seqdb_app, seqdb_user = SeqdbClient.create_local_or_remote(
            AppType.SEQDB,
            app_setup_type=seqdb_client_type,
            local_client_props=local_client_props,
            remote_client_props=remote_client_props,
            no_client_props=no_client_props,
            user_class=SeqdbUser,
            app_composer_class=(
                SeqdbNoAppComposer if seqdb_client_type == "NONE" else SeqdbAppComposer
            ),
            service_type_enum=seqdb_enum.ServiceType,
            repository_type_enum=seqdb_enum.RepositoryType,
            logger=kwargs.get("logger"),
        )
        self._seqdb_app = seqdb_app
        self._seqdb_user = seqdb_user

    @property
    def seqdb_app(self) -> App:
        """Return the local seqdb application or remote command client."""
        return self._seqdb_app

    @property
    def seqdb_user(self) -> SeqdbUser | None:
        """Return the functional user used for seqdb command dispatch."""
        return self._seqdb_user

    def retrieve_phylogenetic_tree(
        self, cmd: command.RetrievePhylogeneticTreeByProfilesCommand
    ) -> model.PhylogeneticTree | None:
        """Calculate a phylogenetic tree in seqdb and convert its domain model.

        Optional ``leaf_id_mapper`` command metadata supplies seqdb leaf names. When
        seqdb returns those names, they must represent UUIDs for the casedb leaf IDs.

        Args:
            cmd: Tree request containing profile, protocol, algorithm, and QC data.

        Returns:
            The calculated tree represented as a casedb model.
        """
        # Prepare seqdb command and calculate tree via seqdb
        leaf_id_mapper = cmd.props.get("leaf_id_mapper")
        if leaf_id_mapper:
            leaf_names = [str(leaf_id_mapper(x)) for x in cmd.profile_ids]
        else:
            leaf_names = None
        seqdb_cmd = seqdb_command.CalculatePhylogeneticTreeCommand(
            user=self.seqdb_user,
            protocol_id=cmd.seqdb_protocol_id,
            tree_algorithm=seqdb_enum.TreeAlgorithm[cmd.tree_algorithm_code.value],
            seq_profile_ids=cmd.profile_ids,
            leaf_names=leaf_names,
            allowed_qc_results=cmd.allowed_qc_results,
        )
        seqdb_phylogenetic_tree: seqdb_model.PhylogeneticTree = self.seqdb_app.handle(
            seqdb_cmd
        )
        # Convert seqdb tree model to casedb model
        phylogenetic_tree = model.PhylogeneticTree(
            tree_algorithm_code=cmd.tree_algorithm_code,
            profile_ids=seqdb_phylogenetic_tree.profile_ids,
            qc_excluded_profile_ids=seqdb_phylogenetic_tree.qc_excluded_profile_ids,
            leaf_ids=(
                [UUID(x) for x in seqdb_phylogenetic_tree.leaf_names]
                if seqdb_phylogenetic_tree.leaf_names is not None
                else None
            ),
            newick_repr=seqdb_phylogenetic_tree.newick_repr,
        )
        return phylogenetic_tree

    def _retrieve_seq_objects_by_ids(
        self, seq_ids: list[UUID]
    ) -> list[seqdb_model.Seq]:
        """Retrieve sequence objects from seqdb by ID."""
        seqs: list[seqdb_model.Seq] = self.seqdb_app.handle(
            seqdb_command.SeqCrudCommand(
                user=self.seqdb_user,
                obj_ids=seq_ids,
                operation=CrudOperation.READ_SOME,
            )
        )
        return seqs

    def retrieve_genetic_sequence_fasta_by_id(
        self,
        cmd: command.RetrieveGeneticSequenceFastaByIdCommand,
    ) -> Iterable[str]:
        """Return seqdb's FASTA iterator for the requested sequence IDs.

        Args:
            cmd: Casedb request containing sequence IDs and wrapping preferences.

        Returns:
            An iterable that yields FASTA content from seqdb.
        """
        seqdb_cmd = seqdb_command.RetrieveSeqFastaCommand(
            user=self.seqdb_user,
            seq_ids=cmd.seq_ids,
            wrap=cmd.wrap,
        )
        fasta_iterator: Iterable[str] = self.seqdb_app.handle(seqdb_cmd)
        return fasta_iterator

    def retrieve_seq_distances_by_seq_profiles(
        self,
        cmd: seqdb_command.RetrieveSeqDistancesBySeqProfilesCommand,
    ) -> list[seqdb_model.FilteredSeqDistance]:
        """Retrieve sequence distances from Seqdb under the functional user."""
        seqdb_cmd = seqdb_command.RetrieveSeqDistancesBySeqProfilesCommand(
            user=self.seqdb_user,
            filter_other_seq_profiles=cmd.filter_other_seq_profiles,
            seq_profile_ids=cmd.seq_profile_ids,
            protocol_id=cmd.protocol_id,
            allowed_qc_results=cmd.allowed_qc_results,
        )
        seq_distances: list[seqdb_model.FilteredSeqDistance] = self.seqdb_app.handle(
            seqdb_cmd
        )
        return seq_distances

    def upload_samples(
        self,
        cmd: seqdb_command.UploadSamplesCommand,
    ) -> seqdb_model.SampleBatchUploadResult:
        """Upload samples to seqdb under the configured functional user.

        The command's original user is restored after successful dispatch.

        Args:
            cmd: Seqdb sample upload command to forward.

        Returns:
            Seqdb's batch upload result.
        """
        user = cmd.user
        cmd.user = self.seqdb_user
        result: seqdb_model.SampleBatchUploadResult = self.seqdb_app.handle(cmd)
        cmd.user = user
        return result

    def add_sample_traces(
        self,
        cmd: seqdb_command.AddSampleTracesCommand,
    ) -> seqdb_model.TraceUpdateResult:
        """Add sample trace entries in seqdb under the configured functional user.

        The command's original user is restored after successful dispatch.

        Args:
            cmd: Seqdb add-sample-traces command to forward.

        Returns:
            Seqdb's per-sample trace update result.
        """
        user = cmd.user
        cmd.user = self.seqdb_user
        result: seqdb_model.TraceUpdateResult = self.seqdb_app.handle(cmd)
        cmd.user = user
        return result

    def crud(self, cmd: command.CrudCommand) -> Any:
        """Forward a CRUD command to seqdb under the configured functional user.

        The command's original user is restored after successful dispatch.

        Args:
            cmd: CRUD command to forward to seqdb.

        Returns:
            The result produced by the seqdb command handler.
        """
        casedb_user = cmd.user
        cmd.user = self.seqdb_user
        result = self.seqdb_app.handle(cmd)
        cmd.user = casedb_user
        return result  # type: ignore[no-any-return]

    def create_file(
        self,
        cmd: seqdb_command.CreateFileCommand,
    ) -> UUID:
        """Create a seqdb file under the configured functional user.

        The command's original user is restored after successful dispatch.

        Args:
            cmd: Seqdb file creation command to forward.

        Returns:
            Identifier of the created file.
        """
        user = cmd.user
        cmd.user = self.seqdb_user
        file_id: UUID = self.seqdb_app.handle(cmd)
        cmd.user = user
        return file_id

    def retrieve_similar_profiles(
        self,
        cmd: seqdb_command.RetrieveSimilarProfilesCommand,
    ) -> list[UUID]:
        """Retrieve similar profile IDs under the configured functional user.

        The command's original user is restored after successful dispatch.

        Args:
            cmd: Seqdb similarity command to forward.

        Returns:
            Identifiers of profiles satisfying the similarity criteria.
        """
        user = cmd.user
        cmd.user = self.seqdb_user
        similar_profile_ids: list[UUID] = self.seqdb_app.handle(cmd)
        cmd.user = user
        return similar_profile_ids

"""Check sample uploads directly and over HTTP on DICT and SQLite."""

import base64
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.enum import UploadAction
from gen_epix.commondb.domain.model import IdentifierForUpload, IdentifierIssuer
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.util import DnaCompactSeqCodec
from test.seqdb.integration.upload_samples.ref_data import (
    SeqUploadRefData,
    create_sample_for_upload,
)
from test.seqdb.seqdb_test_client import SeqdbTestClient


def _upload(
    env: SeqdbTestClient,
    samples: list[model.SampleForUpload],
    user: model.User | None = None,
    **kwargs: Any,
) -> model.SampleBatchUploadResult:
    return env.handle(  # type: ignore[no-any-return]
        command.UploadSamplesCommand(
            user=user or env.get_root_user(),
            sample_batch=model.SampleBatchForUpload(samples=samples, alleles=[]),
            calculate_distances=False,
            **kwargs,
        )
    )


def _stored(env: SeqdbTestClient) -> set[UUID]:
    samples: list[model.Sample] = env.app.handle(
        command.SampleCrudCommand(
            user=env.get_root_user(), operation=CrudOperation.READ_ALL
        )
    )
    return {sample.id for sample in samples if sample.id is not None}


def test_empty_batch(env: SeqdbTestClient) -> None:
    result = _upload(env, [])
    assert result.status == EtlStatus.SKIPPED
    assert result.samples == []


def test_new_sample_with_read_set_and_seq(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    sample = create_sample_for_upload(ref_data)
    sample.read_sets = [
        model.ReadSetForUpload(protocol_id=ref_data.sequencing_protocol_id)
    ]
    sample.seqs = [
        model.SeqForUpload(
            protocol_id=ref_data.assembly_protocol_id,
            contigs=[
                model.Contig(
                    seq="ACGT" + "".join("ACGT"[int(x, 16) % 4] for x in uuid4().hex),
                    seq_format=enum.SeqFormat.STR_DNA,
                )
            ],
        )
    ]
    result = _upload(env, [sample])
    assert result.status == EtlStatus.CREATED
    assert result.samples[0].id is not None
    assert result.samples[0].read_sets is not None
    assert result.samples[0].seqs is not None
    assert result.samples[0].read_sets[0].id is not None
    assert result.samples[0].seqs[0].id is not None


def test_reference_free_dna_compact_upload_and_direct_crud(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    sequence = "ACGTURYSWKMBDHVN"
    encoded = base64.b64encode(DnaCompactSeqCodec.encode([sequence])[0]).decode("ascii")
    sample = create_sample_for_upload(ref_data)
    sample.seqs = [
        model.SeqForUpload(
            protocol_id=ref_data.assembly_protocol_id,
            contigs=[
                model.Contig(seq=encoded, seq_format=enum.SeqFormat.DNA_COMPACT_B64)
            ],
        )
    ]

    result = _upload(env, [sample])
    assert result.status == EtlStatus.CREATED
    assert result.samples[0].id is not None
    assert result.samples[0].seqs is not None
    uploaded_id = result.samples[0].seqs[0].id
    assert uploaded_id is not None
    user = env.get_root_user()
    direct_seq: model.Seq = env.app.handle(
        command.SeqCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.Seq(
                sample_id=result.samples[0].id,
                contigs=[
                    model.Contig(seq=encoded, seq_format=enum.SeqFormat.DNA_COMPACT_B64)
                ],
            ),
        )
    )
    assert direct_seq.id is not None

    for seq_id in (uploaded_id, direct_seq.id):
        stored: model.Seq = env.app.handle(
            command.SeqCrudCommand(
                user=user, operation=CrudOperation.READ_ONE, obj_ids=seq_id
            )
        )
        assert stored.contigs[0].seq == encoded
        assert stored.contigs[0].get_nucleotide_seq() == sequence.lower()
        fasta = env.app.handle(
            command.RetrieveSeqFastaCommand(user=user, seq_ids=[seq_id], wrap=0)
        )
        assert "".join(fasta).endswith(sequence.lower() + "\n")


def test_reference_free_dna_compact_conversion(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    sequence = "ACGTURYSWKMBDHVN"
    sample = create_sample_for_upload(ref_data)
    sample.seqs = [
        model.SeqForUpload(
            protocol_id=ref_data.assembly_protocol_id,
            contigs=[model.Contig(seq=sequence)],
        )
    ]
    result = _upload(env, [sample])
    assert result.status == EtlStatus.CREATED
    assert result.samples[0].seqs
    seq_id = result.samples[0].seqs[0].id
    assert seq_id is not None
    user = env.get_root_user()
    initial: model.Seq = env.app.handle(
        command.SeqCrudCommand(
            user=user, operation=CrudOperation.READ_ONE, obj_ids=seq_id
        )
    )

    for source, target in [
        (enum.SeqFormat.STR_DNA, enum.SeqFormat.DNA_COMPACT_B64),
        (enum.SeqFormat.DNA_COMPACT_B64, enum.SeqFormat.STR_DNA_GZB64),
    ]:
        converted_ids = env.app.handle(
            command.ConvertSeqFormatCommand(
                user=user, seq_ids=[seq_id], from_format=source, to_format=target
            )
        )
        assert converted_ids == [seq_id]
        stored: model.Seq = env.app.handle(
            command.SeqCrudCommand(
                user=user, operation=CrudOperation.READ_ONE, obj_ids=seq_id
            )
        )
        assert stored.seq_hash == initial.seq_hash
        assert stored.contigs[0].id == initial.contigs[0].id
        assert stored.contigs[0].seq_format == target
        assert stored.contigs[0].get_nucleotide_seq() == sequence.lower()


def test_reference_based_upload_conversion_and_fasta(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    user = env.get_root_user()
    suffix = uuid4().hex
    root_seq = "".join("acgt"[int(char, 16) % 4] for char in suffix)
    nested_seq = root_seq + "u"
    target_seq = nested_seq + "n"
    taxon: model.Taxon = env.app.handle(
        command.TaxonCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.Taxon(
                code=f"taxon_{suffix}",
                name=f"taxon_{suffix}",
                rank=enum.TaxonRank.SPECIES,
                ancestor_taxon_ids=[],
            ),
        )
    )
    root: model.RefSeq = env.app.handle(
        command.RefSeqCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.RefSeq(
                code=f"root_{suffix}",
                name=f"root_{suffix}",
                taxon_id=taxon.id,
                seq=root_seq,
            ),
        )
    )
    nested: model.RefSeq = env.app.handle(
        command.RefSeqCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.RefSeq(
                code=f"nested_{suffix}",
                name=f"nested_{suffix}",
                taxon_id=taxon.id,
                seq=base64.b64encode(
                    DnaCompactSeqCodec.encode([nested_seq], root_seq)[0]
                ).decode("ascii"),
                seq_format=enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            ),
        )
    )
    assert root.id is not None
    assert nested.id is not None
    env.create_organization(user, "org91")
    org_user = env.invite_and_register_user(user, "org_user91_1")
    frame = DnaCompactSeqCodec.encode([target_seq], nested_seq)[0]
    sample = create_sample_for_upload(ref_data)
    sample.seqs = [
        model.SeqForUpload(
            protocol_id=ref_data.assembly_protocol_id,
            contigs=[
                model.Contig(
                    seq=base64.b64encode(frame).decode("ascii"),
                    seq_format=enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
                )
            ],
        )
    ]

    result = _upload(env, [sample], user=org_user)
    assert result.status == EtlStatus.CREATED
    assert result.samples[0].seqs
    seq_id = result.samples[0].seqs[0].id
    assert seq_id is not None
    fasta = env.app.handle(
        command.RetrieveSeqFastaCommand(user=user, seq_ids=[seq_id], wrap=0)
    )
    assert "".join(fasta).endswith(target_seq + "\n")

    for source, target, reference_id in [
        (
            enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            root.id,
        ),
        (enum.SeqFormat.DNA_COMPACT_REF_BASED_B64, enum.SeqFormat.STR_DNA, None),
        (enum.SeqFormat.STR_DNA, enum.SeqFormat.DNA_COMPACT_REF_BASED_B64, nested.id),
    ]:
        convert_cmd = command.ConvertSeqFormatCommand(
            user=user,
            seq_ids=[seq_id],
            from_format=source,
            to_format=target,
            to_ref_seq_id=reference_id,
        )
        if env.use_endpoints:
            assert env.endpoint_test_client is not None
            response = env.endpoint_test_client.test_client.post(
                env.default_route_prefix + "/convert/seq_format",
                headers=env.endpoint_test_client.get_headers(convert_cmd),
                json=json.loads(convert_cmd.model_dump_json(exclude={"user"})),
            )
            assert response.status_code == 200, response.text
            assert response.json() == [str(seq_id)]
        else:
            assert env.app.handle(convert_cmd) == [seq_id]
        fasta = env.app.handle(
            command.RetrieveSeqFastaCommand(user=user, seq_ids=[seq_id], wrap=0)
        )
        assert "".join(fasta).endswith(target_seq + "\n")

    # A structurally valid frame may still lie about the decoded digest.
    tampered = bytearray(frame)
    tampered[DnaCompactSeqCodec._HEADER.size - 64] ^= 1
    tampered[-32:] = hashlib.sha256(tampered[:-32]).digest()
    missing_frame = DnaCompactSeqCodec.encode([target_seq], root_seq + "nnn")[0]
    for bad_frame in (tampered, missing_frame):
        bad_sample = create_sample_for_upload(ref_data)
        bad_sample.seqs = [
            model.SeqForUpload(
                protocol_id=ref_data.assembly_protocol_id,
                contigs=[
                    model.Contig(
                        seq=base64.b64encode(bad_frame).decode("ascii"),
                        seq_format=enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
                    )
                ],
            )
        ]
        bad_result = _upload(env, [bad_sample], user=org_user)
        assert bad_result.status == EtlStatus.FAILED
        assert bad_result.samples[0].seqs
        assert bad_result.samples[0].seqs[0].has_log_code("76d8d68f")
        stored_samples: list[model.Sample] = env.app.handle(
            command.SampleCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        )
        assert bad_sample.sample is not None
        assert bad_sample.sample.code not in {item.code for item in stored_samples}


def test_read_set_may_reference_its_protocol_by_code(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    sample = create_sample_for_upload(ref_data)
    sample.read_sets = [model.ReadSetForUpload(protocol_code="upload_sequencing")]

    result = _upload(env, [sample])

    assert result.status == EtlStatus.CREATED
    assert result.samples[0].read_sets is not None
    read_set_id = result.samples[0].read_sets[0].id
    read_sets: list[model.ReadSet] = env.app.handle(
        command.ReadSetCrudCommand(
            user=env.get_root_user(), operation=CrudOperation.READ_ALL
        )
    )
    assert [x.protocol_id for x in read_sets if x.id == read_set_id] == [
        ref_data.sequencing_protocol_id
    ]


def test_upload_actions_and_verify_only(
    env: SeqdbTestClient, ref_data: SeqUploadRefData
) -> None:
    sample = create_sample_for_upload(ref_data)
    created = _upload(env, [sample])
    assert created.status == EtlStatus.CREATED
    sample.id = created.samples[0].id
    assert (
        _upload(env, [sample], on_exists=UploadAction.SKIP).status == EtlStatus.SKIPPED
    )
    assert sample.sample is not None
    sample.sample.props = {"revision": 2}
    assert (
        _upload(env, [sample], on_exists=UploadAction.UPDATE).status
        == EtlStatus.UPDATED
    )
    assert (
        _upload(env, [sample], on_exists=UploadAction.ERROR).status == EtlStatus.FAILED
    )

    new_sample = create_sample_for_upload(ref_data)
    assert (
        _upload(env, [new_sample], on_new=UploadAction.SKIP).status == EtlStatus.SKIPPED
    )
    assert (
        _upload(env, [new_sample], on_new=UploadAction.ERROR).status == EtlStatus.FAILED
    )
    before = _stored(env)
    verified = _upload(env, [new_sample], verify_only=True)
    assert verified.status == EtlStatus.SKIPPED
    assert verified.samples[0].is_new is True
    assert _stored(env) == before


def test_allele_profile_uses_reference_data(
    env: SeqdbTestClient,
    ref_data: SeqUploadRefData,
    allele_ref_data: tuple[UUID, UUID],
) -> None:
    user = env.get_root_user()
    locus_id, protocol_id = allele_ref_data
    allele = model.AlleleForUpload(
        seq="ACGTACGT", seq_format=enum.SeqFormat.STR_DNA, locus_id=locus_id
    )
    assert allele.id is not None
    sample = create_sample_for_upload(ref_data)
    sample.seq_profiles = [
        model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_id=protocol_id,
            seq_profile_type=enum.SeqProfileType.ALLELE,
            format=enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            allele_ids=[allele.id],
            content_hash=model.SeqProfile.get_allele_profile_hash([allele.id]),
        )
    ]
    result: model.SampleBatchUploadResult = env.handle(
        command.UploadSamplesCommand(
            user=user,
            sample_batch=model.SampleBatchForUpload(samples=[sample], alleles=[allele]),
            calculate_distances=False,
        )
    )
    assert result.status == EtlStatus.CREATED
    assert result.samples[0].seq_profiles is not None
    assert result.samples[0].seq_profiles[0].status == EtlStatus.CREATED


@pytest.mark.parametrize("child_field", ["read_sets", "seqs"])
def test_conflicting_child_identifier_is_in_http_response(
    env: SeqdbTestClient, ref_data: SeqUploadRefData, child_field: str
) -> None:
    if env.endpoint_test_client is None:
        pytest.skip("Raw HTTP response requires endpoints")
    user = env.get_root_user()
    issuer: IdentifierIssuer = env.app.handle(
        command.IdentifierIssuerCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=IdentifierIssuer(code=f"issuer_{uuid4().hex}", name="Upload test"),
        )
    )
    identifier = IdentifierForUpload(
        identifier_issuer_id=issuer.id, external_id=f"reads_{uuid4().hex}"
    )
    child_model = (
        model.ReadSetForUpload if child_field == "read_sets" else model.SeqForUpload
    )
    protocol_id = (
        ref_data.sequencing_protocol_id
        if child_field == "read_sets"
        else ref_data.assembly_protocol_id
    )
    sample = create_sample_for_upload(ref_data)
    setattr(
        sample,
        child_field,
        [child_model(id=uuid4(), protocol_id=protocol_id, identifiers=[identifier])],  # type: ignore[call-arg]
    )
    first = _upload(env, [sample])
    assert first.status == EtlStatus.CREATED
    sample.id = first.samples[0].id
    sample.sample = None
    setattr(
        sample,
        child_field,
        [child_model(id=uuid4(), protocol_id=protocol_id, identifiers=[identifier])],  # type: ignore[call-arg]
    )
    cmd = command.UploadSamplesCommand(
        user=user,
        sample_batch=model.SampleBatchForUpload(samples=[sample], alleles=[]),
        on_exists=UploadAction.UPDATE,  # type: ignore[call-arg]
        calculate_distances=False,
    )
    client = env.endpoint_test_client
    response = client.test_client.post(
        env.default_route_prefix + "/upload/samples",
        headers=client.get_dummy_jwt_header(user.get_key()),
        json=json.loads(cmd.model_dump_json(exclude={"user"})),
    )
    assert response.status_code == 200
    identifier_result = response.json()["samples"][0][child_field][0]["identifiers"][0]
    assert identifier_result["status"] == EtlStatus.FAILED.value
    assert "0561ecd7" in {item["code"] for item in identifier_result["logs"]}


def test_malformed_body_returns_422(env: SeqdbTestClient) -> None:
    if env.endpoint_test_client is None:
        pytest.skip("HTTP validation requires endpoints")
    user = env.get_root_user()
    client = env.endpoint_test_client
    response = client.test_client.post(
        env.default_route_prefix + "/upload/samples",
        headers=client.get_dummy_jwt_header(user.get_key()),
        json={"sample_batch": {"samples": [{"sample": {"code": "incomplete"}}]}},
    )
    assert response.status_code == 422

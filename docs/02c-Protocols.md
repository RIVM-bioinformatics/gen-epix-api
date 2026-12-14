Creation Date: December 9, 2026

# SEQDB Protocols

This chapter describes what a SEQDB protocol identifies, how protocol codes and ids are
handled, and how sample uploads can register protocols. Protocol codes are owned by
callers: SEQDB stores and compares them but does not parse or derive them. How an upload
carries and stores protocols is in [Batch Upload](./02b-Batch-Upload.md) §8 and §10.
(Source: `gen_epix/seqdb/domain/model/seq/protocol.py`)

---

## 1. What a Protocol Identifies

A `Protocol` is reference data: the method that produced a result. Every sequence,
classification and profile links to one by `protocol_id`. Its `protocol_type` decides which
results it may produce and which other fields it carries. (Source:
`gen_epix/seqdb/domain/model/seq/protocol.py`)

A result points only at its protocol. A `SeqProfile` has a sample, a sequence and a
protocol, and **no set of its own**. The set its content is expressed against comes from
the protocol, and is used in two places:

| Use | What it reads | Where |
|---|---|---|
| Profile content | An allele profile uploaded as a locus → allele map is turned into an allele array in the order of the protocol's `locus_set_id` | `_convert_allele_profiles_to_ids` |
| Comparability | Distances are computed per group of profiles whose protocols share a `locus_set_id` (or `ref_seq_id`); a distance protocol covers the profile protocols with its set | `calculate_seq_distance` |

(Source: `gen_epix/seqdb/services/seq/upload_verify_batch_refdata.py`; Source:
`gen_epix/seqdb/services/seq/calculate_seq_distance.py`)

So the set is part of what a protocol is. The set kind follows from the type
(`Protocol.get_set_field`):

| Protocol type | Set field |
|---|---|
| `SEQ_CLASSIFICATION` | `seq_category_set_id` |
| `SEQ_PROFILE`, locus-based profile type | `locus_set_id` |
| `SEQ_PROFILE`, reference-based profile type | `ref_seq_id` |
| Any other type | none |

For `SEQ_PROFILE`, the profile type determines the required set identifier:
ALLELE, MLVA and LOCUS require `locus_set_id`; SNP requires `ref_seq_id`; KMER
requires neither. For `SEQ_DISTANCE`, the profile type is inferred from
`seq_distance_type` and the same requirements apply.

---

## 2. Code and Id

The protocol `code` is an opaque, caller-supplied string. SEQDB does not impose a format,
interpret parts of it, or derive it from a commit, protocol type or set. Consumers that
need structured codes or version conventions must implement and validate them outside
this model.

The id can be reproducibly derived with `Protocol.derive_id` from the commit hash,
protocol type and type-dependent fields, in that order. This id does not depend on the
protocol code. For a stored protocol with a commit hash, the model derives the id when
omitted and verifies any supplied id. `ProtocolForUpload` defers derivation until set
codes have been resolved. (Source:
`gen_epix/seqdb/domain/model/seq/protocol.py`)

`git_repository_uri` describes the source repository and is not part of the protocol's
identity. The protocol code remains caller-managed and is not inferred from that URI.

---

## 3. Set Codes

For upload, a set code is the `code` of the set itself: the locus set, sequence category
set or reference sequence. SEQDB resolves it to the set's id. The set ids are not derived
from the code: a set is reference data with its own id.


---

## 4. Uniqueness

Two rules are applied by protocol CRUD and by a sample upload alike:

| Rule | Key | Why |
|---|---|---|
| The code is unique | `code` | The code is the protocol's external reference |
| One protocol per commit, type and set | (`protocol_type`, `git_commit_hash`, `ref_seq_id`, `seq_category_set_id`, `locus_set_id`) | Prevents a commit's results for one set being split over two protocols |

The second rule rejects the same commit registered twice for the same type and set,
regardless of its caller-supplied code. A protocol without a commit hash is not subject to
it. (Source: `gen_epix/seqdb/services/seq/crud_protocol.py`;
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py`)

Two protocols are the same protocol when they have equal `id`, `code`,
`protocol_type`, `git_commit_hash`, set ids and `seq_profile_type`. Other fields, such as
the name, description or repository URI, do not count. (Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py`)

---

## 5. What an Upload May Register

A sample upload may carry new protocols (`ProtocolForUpload`). It creates them without
the protocol CRUD permission, so callers should only include protocols they are
authorized to register. The model and upload service do not enforce application-specific
protocol lineage.

**The model**, `ProtocolForUpload`:

- Takes a caller-supplied protocol `code` and any required set code
  (`locus_set_code`, `seq_category_set_code` or `ref_seq_code`). Optional set references
  are accepted where the protocol type allows them.
- Requires `git_repository_uri` and `git_commit_hash`.
- Allows any `ProtocolType`, subject to the normal type-dependent field validation.
- Derives `id` with `derive_id`; the caller-supplied code is retained unchanged.
- `to_protocol()` returns the `Protocol` to store, without the upload-only fields.

(Source: `gen_epix/seqdb/domain/model/seq/upload.py`)

**The upload** then requires, per batch protocol:

1. Its set code names a stored set. The set id is filled in from it (error `b318eb37`
   otherwise).
2. The uniqueness rules of §4 hold against the stored protocols and the other batch
   protocols (error `963202a5`). A stored protocol that is the same protocol is skipped.

No application-specific lineage check is made. Applications that permit protocol
registration in sample uploads must enforce any additional authorization or lineage rules
outside this generic protocol model and upload service. (Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py`)

---

## 6. Adding Protocols

| Change | What to do |
|---|---|
| A protocol in a sample upload | Supply its unique code, commit and any required set reference; ensure the caller is authorized to register it |
| A protocol managed as reference data | Create or update it through protocol CRUD |
| A code convention or pipeline relationship | Implement and validate it in the consuming application |

## Evidence Sources

- `gen_epix/seqdb/domain/model/seq/protocol.py#L31-L345`
- `gen_epix/seqdb/domain/model/seq/upload.py#L480-L662`
- `gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L1-L379`
- `gen_epix/seqdb/services/seq/crud_protocol.py#L43-L116`
- `gen_epix/seqdb/services/seq/upload_verify_batch_refdata.py#L125-L171`
- `gen_epix/seqdb/services/seq/calculate_seq_distance.py#L175-L200`
- `gen_epix/seqdb/services/seq/calculate_seq_distance.py#L1105-L1125`
- `gen_epix/seqdb/domain/command/seq.py#L32-L72`

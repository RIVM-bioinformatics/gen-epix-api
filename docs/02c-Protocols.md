Creation Date: December 9, 2026

# SEQDB Protocols

This chapter describes what a SEQDB protocol identifies, how the code and id of a pipeline's
protocol are derived, and the rules that keep them from colliding when one pipeline is
used for several sets, several taxa and many commits. The rules apply to protocols created
as reference data and to protocols registered by a sample upload. How an upload carries
and stores them is in [Batch Upload](./02b-Batch-Upload.md) §8 and §10. (Source:
`gen_epix/seqdb/domain/model/seq/protocol.py#L31-L345`)

---

## 1. What a Protocol Identifies

A `Protocol` is reference data: the method that produced a result. Every sequence,
classification and profile links to one by `protocol_id`. Its `protocol_type` decides which
results it may produce and which other fields it carries. (Source:
`gen_epix/seqdb/domain/model/seq/protocol.py#L31-L52`)

A result points only at its protocol. A `SeqProfile` has a sample, a sequence and a
protocol, and **no set of its own**. The set its content is expressed against comes from
the protocol, and is used in two places:

| Use | What it reads | Where |
|---|---|---|
| Profile content | An allele profile uploaded as a locus → allele map is turned into an allele array in the order of the protocol's `locus_set_id` | `_convert_allele_profiles_to_ids` |
| Comparability | Distances are computed per group of profiles whose protocols share a `locus_set_id` (or `ref_seq_id`); a distance protocol covers the profile protocols with its set | `calculate_seq_distance` |

(Source: `gen_epix/seqdb/services/seq/upload_verify_batch_refdata.py#L125-L171`; Source:
`gen_epix/seqdb/services/seq/calculate_seq_distance.py#L175-L200`; Source:
`gen_epix/seqdb/services/seq/calculate_seq_distance.py#L1105-L1125`)

So the set is part of what a protocol is. The set kind follows from the type
(`Protocol.get_set_field`):

| Protocol type | Set field |
|---|---|
| `SEQ_CLASSIFICATION` | `seq_category_set_id` |
| `SEQ_PROFILE`, locus-based profile type | `locus_set_id` |
| `SEQ_PROFILE`, reference-based profile type | `ref_seq_id` |
| Any other type | none |

(Source: `gen_epix/seqdb/domain/model/seq/protocol.py#L244-L269`)

---

## 2. Pipeline × Set × Version

A protocol of a versioned pipeline has three parts:

| Part | What it is | Varies with |
|---|---|---|
| **Pipeline** | A stable `pipeline_code` for the tool whose output is read, with the protocol type (and profile type) | the tool |
| **Set** | The locus set, seq category set or reference sequence the results are expressed against | taxon and scheme |
| **Version** | The git commit hash of the pipeline, or `FALLBACK_DEFAULT` for results whose commit is not known | the run |

A protocol is one pipeline × set × version. **One commit gives one protocol per protocol
type and set it produces results for.** This covers three cases that a protocol keyed on
the commit alone cannot:

1. **One run, several schemes.** A typing tool that produces an MLST, a cgMLST and a wgMLST
   profile in one run gives three protocols per commit, one per locus set.
2. **One tool, a second scheme.** A cgMLST caller that is pointed at a wgMLST schema
   produces `TAXON.WGMLST` profiles next to its `TAXON.CGMLST` ones, from the same commit.
3. **One tool, a second taxon.** The same commit run for two taxa produces profiles on two
   different locus sets.

The protocol type is part of the identity too: one commit may give an MLST profile and a
sequence type classification, whose set codes may coincide.

---

## 3. Code and Id

### Code format

```text
<PIPELINE_CODE>.<PROTOCOL_TYPE>[.<SET_CODE>].<VERSION>
```

| Part | Rules |
|---|---|
| `PIPELINE_CODE` | Upper case letters, digits and underscores, starting with a letter; no dots. Immutable once used |
| `PROTOCOL_TYPE` | The `ProtocolType` name |
| `SET_CODE` | The code of the set (§4); left out for a type without a set. May contain dots |
| `VERSION` | The lower-case 40-character git commit hash, or `FALLBACK_DEFAULT` |

Parsing is unambiguous: the first part is the pipeline, the second the type, the last the
version, and anything in between is the set. `Protocol.derive_code` builds a code and checks
each part; `Protocol.split_code` takes one apart and rejects a code `derive_code` would not
make. (Source: `gen_epix/seqdb/domain/model/seq/protocol.py#L56-L68`; Source:
`gen_epix/seqdb/domain/model/seq/protocol.py#L271-L338`)

Examples:

```text
ASSEMBLER.ASSEMBLY.818520be6d1c1a0f3c9b8f8a3f1e1d2c4b5a6978
CGMLST_CALLER.SEQ_PROFILE.SALM.CGMLST.5ba7d329aa01b2c3d4e5f60718293a4b5c6d7e8f
CGMLST_CALLER.SEQ_PROFILE.SALM.WGMLST.5ba7d329aa01b2c3d4e5f60718293a4b5c6d7e8f
SEROTYPER.SEQ_CLASSIFICATION.SALM.SEROTYPE.fb0ce5fa00112233445566778899aabbccddeeff
CGMLST_CALLER.SEQ_PROFILE.SALM.CGMLST.FALLBACK_DEFAULT
```

The second and third are case 2 above: the same commit, two protocols.

### Id

The id of a protocol with a commit is `Protocol.derive_id` of its identity fields
(`Protocol.ID_FIELD_NAMES`): the protocol type, the git commit hash, the set ids, the profile
type and the distance type. It is the uuid5, in `Protocol.ID_NAMESPACE`, of their values
joined with dots. The pipeline code is not part of it: the code and the id follow from the
same parts, except the pipeline code, which only the code carries. A commit hash is required
to derive an id, so a protocol without one may have any id.

The model itself does not require a protocol's id to equal the derived one. A protocol
registered by an upload gets the derived id (§6); a protocol created as reference data is
given its id by whoever creates it, who should use `derive_id`, or later uploads of the same
commit conflict with it.

The identity fields cannot be updated once a protocol is stored (error `0fe6080c`), since
the id was derived from them. (Source: `gen_epix/seqdb/domain/model/seq/protocol.py#L129-L142`;
Source: `gen_epix/seqdb/domain/model/seq/protocol.py#L242-L298`; Source:
`gen_epix/seqdb/services/seq/crud_protocol.py#L86-L116`)

### The repository is not part of the identity

`git_repository_uri` describes where the pipeline lives; it is not in the code and not
compared when deciding whether two protocols are the same (§5). A renamed or moved
repository keeps its pipeline code, and its new commits are protocols of the same pipeline.
The pipeline code is what ties a protocol to its pipeline.

---

## 4. Set Codes

The set part is the `code` of the set itself: the locus set, seq category set or reference
sequence. SEQDB resolves the code to the set's id. The set ids are not derived from the
code: a set is reference data with its own id.

Convention for set codes, documented here and not enforced:

```text
<TAXON>.<KIND>[.<VARIANT>]
```

- `TAXON` is a short taxon code (`SALM`, `MRSA`, ...). It is a naming convention only.
  SEQDB's `Taxon` model is not linked to sets.
- `KIND` is from a small vocabulary: `MLST`, `CGMLST`, `WGMLST`, `SEROTYPE`, `SNP`, `MLVA`, ...
- `VARIANT` only when a taxon gets a second scheme of one kind.

The kind alone (`CGMLST`) cannot be the set: a locus set is a specific ordered list of
loci, different per taxon, and a kind-only code would bring back case 3 of §2. A set code
is immutable once used, since protocol codes contain it.

---

## 5. Uniqueness

Two rules, applied by protocol CRUD and by a sample upload alike:

| Rule | Key | Why |
|---|---|---|
| The code is unique | `code` | The code is the protocol's natural key |
| One protocol per commit, type and set | (`protocol_type`, `git_commit_hash`, `ref_seq_id`, `seq_category_set_id`, `locus_set_id`) | A commit's results for one set must not be split over two protocols, or their profiles would not be grouped together |

The second rule allows cases 1–3 of §2 and still rejects the same commit registered twice
under two pipeline codes. A protocol without a commit hash is not subject to it. (Source:
`gen_epix/seqdb/services/seq/crud_protocol.py#L43-L86`; Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L235-L340`)

Two protocols are **the same protocol** when they have equal `id`, `code`,
`protocol_type`, `git_commit_hash`, set ids and `seq_profile_type`. Other fields, such as
the name, description or repository URI, do not count. (Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L28-L40`)

---

## 6. What an Upload May Register

A sample upload may carry new protocols (`ProtocolForUpload`), so that a new commit of a
known pipeline needs no reference data change first. Since it creates them without the
protocol CRUD permission, it only accepts new versions of what reference data already
holds.

**The model**, `ProtocolForUpload`:

- Takes `pipeline_code` and the set code that matches its type (`locus_set_code`,
  `seq_category_set_code` or `ref_seq_code`); the other set fields must be empty.
- Requires `git_repository_uri` and `git_commit_hash`.
- Allows only the protocol types in `ProtocolTypeSet.REGISTRABLE_IN_UPLOAD`.
- Fills in `code` with `derive_code`; a given code must equal the derived one.
- Fills in `id` with `derive_id` once its set id is known. Its set id is usually not given,
  only its set code, so its id stays the null id until the upload has resolved the set code.
  A given id must equal the derived one (error `963202a5` in the upload).
- `to_protocol()` returns the `Protocol` to store, with the derived id and without the
  upload-only fields.

Since the id of a new protocol is usually not known before the upload, the sequences, read
sets, profiles and classifications of the batch refer to it by `protocol_code`, with
`protocol_id` left empty. The upload resolves the code against the batch protocols and the
stored ones. `trim_protocols` and `merge` deduplicate the batch protocols by code while
their id is the null id.

(Source: `gen_epix/seqdb/domain/model/seq/upload.py#L480-L662`)

**The upload** then requires, per batch protocol:

1. Its set code names a stored set. The set id is filled in from it, and the id derived
   (error `b318eb37` otherwise).
2. The uniqueness rules of §5 hold against the stored protocols and the other batch
   protocols (error `963202a5`). A stored protocol that is the same protocol is skipped.
3. An **anchor** exists: a stored protocol with a git commit hash, the same pipeline code
   (the first part of its code), and equal protocol type, profile type and set ids (error
   `97f7a4af`). The repository URI is not compared.

(Source: `gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L67-L135`; Source:
`gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L180-L362`)

Consequences:

- **A brand-new pipeline, or a pipeline on a new set, needs reference data first**: at
  least one protocol of that pipeline and set with a commit hash. After that, every new
  commit can come in with the samples.
- **A protocol that never had a commit never gets one through an upload.** Protocols such
  as `SEQUENCING`, `TAXONOMY` and `SEQ_DISTANCE` are not registrable, and an anchor must
  itself have a commit hash. So a fixed protocol cannot grow versions unseen.
- A fallback protocol (`...FALLBACK_DEFAULT`) is reference data like any other protocol
  without a commit; it is not an anchor.

---

## 7. Adding Pipelines, Sets and Commits

| Change | What to do |
|---|---|
| A new commit of a known pipeline and set | Nothing in reference data: the upload registers it |
| A known pipeline on a new set (new scheme or taxon) | Create the set, then a protocol of the pipeline on that set with a commit hash (the anchor) |
| A new pipeline | Choose a new pipeline code, then create its anchors per type and set |
| A renamed repository | Nothing: the pipeline code stays; new protocols carry the new URI |
| A renamed pipeline code or set code | Not supported: both are part of stored codes and ids |

---

## Evidence Sources

- `gen_epix/seqdb/domain/model/seq/protocol.py#L31-L345`
- `gen_epix/seqdb/domain/model/seq/upload.py#L480-L662`
- `gen_epix/seqdb/services/seq/upload_verify_batch_protocols.py#L1-L379`
- `gen_epix/seqdb/services/seq/crud_protocol.py#L43-L116`
- `gen_epix/seqdb/services/seq/upload_verify_batch_refdata.py#L125-L171`
- `gen_epix/seqdb/services/seq/calculate_seq_distance.py#L175-L200`
- `gen_epix/seqdb/services/seq/calculate_seq_distance.py#L1105-L1125`
- `gen_epix/seqdb/domain/command/seq.py#L32-L72`

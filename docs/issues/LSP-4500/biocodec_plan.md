# LSP-4500: Refactoring biological sequence codecs

This is a design and implementation plan, not a change to the stored formats.
Start from the [existing codecs](../../../gen_epix/biocodec/seq/) and the
[implementation report](report.md). Standardize the contract, not the compression
algorithms. The general requirements also apply to audio, video and images;
only sequence codecs are in scope for implementation.

## 1. General codec requirements

| ID | namy | Description | Priority |
| --- | --- | --- | --- |
| G01 | Encoding | Convert native data into a binary representation. | Mandatory |
| G02 | Decoding | Reconstruct native data from a binary representation. | Mandatory |
| G03 | Losslessness | Guarantee exact reconstruction when operating in lossless mode. | Mandatory contract |
| G04 | Lossy encoding | Allow controlled information loss according to domain-specific criteria. | Optional |
| G05 | Metadata inspection | Retrieve information without decoding the entire payload. | Mandatory |
| G06 | Self-identification | Identify the codec and its format version. | Mandatory |
| G07 | Integrity verification | Detect corrupted or incomplete encoded data. | Mandatory |
| G08 | Input validation | Reject unsupported or invalid input explicitly. | Mandatory |
| G09 | Configuration | Support configurable encoding parameters. | Mandatory |
| G10 | Determinism | Produce reproducible output for identical inputs and settings. | Recommended |
| G11 | Streaming | Encode and decode incrementally. | Optional |
| G12 | Random access | Decode a selected portion without decoding everything preceding it. | Optional |
| G13 | Batch processing | Efficiently encode or decode multiple objects. | Recommended |
| G14 | Parallel processing | Allow independent work to be distributed across threads or processes. | Recommended |
| G15 | Reference-based encoding | Exploit similarities with external or previously encoded data. | Optional |
| G16 | Progressive decoding | Reconstruct increasingly detailed approximations. | Optional |
| G17 | Transcoding | Convert between encoded representations. | Optional |

## 2. Seq codec requirements

`-` denotes an additional sequence-specific requirement. Priorities apply to
the new contract; section 3 describes exceptions for reading legacy data.

| ID | General requirement ID | namy | Description | Priority |
| --- | --- | --- | --- | --- |
| S01 | G01 | Encoding | Accept DNA, RNA or protein strings according to the codec's supported `Alphabet` values. Produce one independent binary frame per sequence, apart from an explicitly declared reference. | Mandatory |
| S02 | G02 | Decoding | Return canonical strings in input order. Check each frame's decoded length against a caller-supplied limit before allocating from declared sizes and during reconstruction. | Mandatory |
| S03 | G03 | Losslessness | Reconstruct every canonical symbol exactly, including ambiguity codes, retained gaps and stops. Never substitute `t` for `u` or vice versa. | Mandatory |
| S04 | G04 | Lossy encoding | Do not offer lossy sequence encoding in this refactor. Explicit input normalization is separate from compression. | Out of scope |
| S05 | G05 | Inspection | Return available metadata without decoding or fetching a reference by default. Allow explicit decoding to obtain otherwise unavailable properties. | Mandatory |
| S06 | G06 | Format identity | Identify each typed format by its `CodecId` magic number, format version and concrete `Alphabet`, independently of Python class names and SeqDB format numbers. | Mandatory |
| S07 | G07 | Integrity | Reject invalid framing, unsupported versions, truncation, invalid symbols, mismatched references and inconsistent lengths, checksums or content hashes. | Mandatory |
| S08 | G08 | Capability checks | Validate the entire encode request against the selected codec before encoding any target. Never silently downgrade a type, drop a reference or switch codecs. | Mandatory |
| S09 | G09 | Configuration | Accept `alphabet: Alphabet`, `filter_gaps: bool` and `ref_seq: str \| None`. Distinguish an absent reference from an empty reference. | Mandatory |
| S10 | G10 | Reproducibility | For a fixed encoder version, dependencies and settings, produce identical frames regardless of batch position or prior calls. | Recommended |
| S11 | G11 | Streaming | If advertised, process successive chunks with bounded working memory and verify the completed object. | Optional |
| S12 | G12 | Region access | If advertised, accept zero-based, half-open residue ranges over canonical positions, counting retained gaps. Document restart points and dependencies. | Optional |
| S13 | G13 | Batches | Preserve order, duplicates, empty strings and empty batches. Resolve automatic types per target. Reject a failed batch without returning partial results. | Mandatory |
| S14 | G14 | Parallelism | Keep per-request state local. Independent frames must not share mutable encoder or decoder state. | Recommended |
| S15 | G15 | References | Declare whether a reference is forbidden, optional or required. Record its canonical hash when used and verify it before reconstruction. | Mandatory contract |
| S16 | G16 | Progressive decoding | Do not treat an approximate or partially verified sequence as fully decoded. | Optional |
| S17 | G17 | Transcoding | Preserve canonical content and identity across compatible formats; validate destination capabilities and resolve source and destination references separately. | Optional |
| S18 | - | Canonical representation | Use lowercase ASCII containing only symbols allowed by the resolved `Alphabet`. No headers, whitespace or implicit substitutions. | Mandatory |
| S19 | - | Alphabet detection | For `AUTO_DETECT`, select the smallest symbol superset using the deterministic rule below. An explicit type is authoritative even if a narrower type fits. | Mandatory |
| S20 | - | Sequence identity | Use the first 128 bits of SHA-256 over the respective canonical lowercase ASCII sequence for both target and reference identities. Preserve existing SeqDB UUIDs. | Mandatory |
| S21 | - | Compatibility | Continue reading existing gzip, DNA-COMPACT and JDNA data without rewriting stored objects; SeqDB accepts only ungapped IUPAC DNA after filtering gaps. | Mandatory |

## 3. Seq codec design

### 3.1 Static interface

Keep [SeqCodec](../../../gen_epix/biocodec/seq/base.py) as the ABC. Use
non-instantiable classes with `@staticmethod` operations, not instance state
or `@classmethod` dispatch. Each concrete static entry point passes its own
frozen capability or codec class explicitly to shared helpers. No mutable
global configuration, codec registry or general media hierarchy is needed.

Use singular operations for one sequence and explicit `*_many` operations
for batches. The common interface is:

| Method | Responsibility | Requirement |
| --- | --- | --- |
| `encode()` | Encode one native object. | Mandatory |
| `decode()` | Decode and validate one object. | Mandatory |
| `get_info()` | Retrieve metadata without full decoding by default. | Mandatory |
| `validate()` | Check structural or complete integrity. | Mandatory |
| `get_capabilities()` | Describe supported features. | Mandatory |
| `encode_many()` | Encode an iterable of objects, returning all frames. | Mandatory for sequence codecs |
| `decode_many()` | Decode an iterable of frames, returning all objects. | Mandatory for sequence codecs |
| `encode_stream()` | Lazily yield one frame per input sequence. | Supported by sequence codecs |
| `decode_stream()` | Lazily yield one sequence per input frame. | Supported by sequence codecs |
| `decode_region()` | Decode a selected logical region. | Supported by full-frame decoding |
| `build_index()` | Construct a random-access index. | Raises `UnsupportedOperationError` for current codecs |
| `get_dependencies()` | Identify required references or dictionaries. | Supported by sequence codecs |
| `estimate_encoded_size()` | Estimate storage requirements without encoding. | Supported; approximate |
| `transcode()` | Convert one frame to another codec or reference. | Supported |
| `transcode_many()` | Convert an iterable of frames. | Supported |
| `transcode_stream()` | Lazily convert frames as they arrive. | Supported |

Use `alphabet` as a keyword-only parameter in the completed typed codec
implementation. The current legacy writers do not yet accept `alphabet` and
the inherited public operations are class methods rather than the static
methods specified above; concrete classes are also still instantiable.
Proposed public signatures:

```python
encode(sequence: str, ref_seq: str | None = None,
       filter_gaps: bool = False, *,
       alphabet: Alphabet = Alphabet.AUTO_DETECT) -> bytes
encode_many(sequences: Iterable[str], ref_seq: str | None = None,
       filter_gaps: bool = False, *,
       alphabet: Alphabet = Alphabet.AUTO_DETECT) -> list[bytes]
decode(sequence: bytes, ref_seq: str | None = None,
       max_decoded_length: int | None = None) -> str
decode_many(sequences: Iterable[bytes], ref_seq: str | None = None,
            max_decoded_length: int | None = None) -> list[str]
encode_stream(sequences: Iterable[str], ref_seq: str | None = None,
              filter_gaps: bool = False, *,
              alphabet: Alphabet = Alphabet.AUTO_DETECT) -> Iterator[bytes]
decode_stream(sequences: Iterable[bytes], ref_seq: str | None = None,
              max_decoded_length: int | None = None) -> Iterator[str]
get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo
validate(encoded_seq: bytes, *, full: bool = True,
         ref_seq: str | None = None,
         max_decoded_length: int | None = None) -> None
get_capabilities() -> SeqCodecCapability
get_dependencies(encoded_seq: bytes) -> tuple[bytes, ...] | None
decode_region(encoded_seq: bytes, start: int, end: int,
              ref_seq: str | None = None,
              max_decoded_length: int | None = None) -> str
build_index(encoded_seq: bytes, ref_seq: str | None = None) -> object
estimate_encoded_size(sequence: str, ref_seq: str | None = None,
                      filter_gaps: bool = False) -> int
transcode(encoded_seq: bytes, target_codec: type[SeqCodec], *,
          ref_seq: str | None = None, target_ref_seq: str | None = None,
          filter_gaps: bool = False,
          max_decoded_length: int | None = None) -> bytes
transcode_many(encoded_seqs: Iterable[bytes], target_codec: type[SeqCodec], *,
               ref_seq: str | None = None, target_ref_seq: str | None = None,
               filter_gaps: bool = False,
               max_decoded_length: int | None = None) -> list[bytes]
transcode_stream(encoded_seqs: Iterable[bytes], target_codec: type[SeqCodec], *,
                 ref_seq: str | None = None, target_ref_seq: str | None = None,
                 filter_gaps: bool = False,
                 max_decoded_length: int | None = None) -> Iterator[bytes]
```

- Batch methods consume their input once and return a list only after the whole
  operation succeeds. Stream methods are lazy generators of independent frames
  or sequences, not chunk-level streaming of a single sequence. Errors occur
  during iteration, so previously yielded results remain delivered. They
  validate shared options even for an empty iterable. Do not introduce separate
  `encode_many_iter()` or `decode_many_iter()` aliases with identical behavior.
  The current JDNA stream rebuilds its reference index per item; its batch
  encoder can reuse that index.
- `get_info()` inspects one frame. With `decode=False`, never reconstruct
  the sequence, even partially. Return `None` for unavailable properties.
  With `decode=True`, first inspect the frame, then decode only if doing so
  can supply missing information. Reuse one reconstruction for all derived
  properties. Do not fetch references or invent missing declarations.
  Propagate inspection and decoding errors; `None` is not an error fallback.
  Neither mode guarantees full validation. Callers needing a size limit on
  untrusted input should use bounded `decode()` rather than opt into inflation.
- `validate(full=False)` checks structure, bounds, version, flags,
  declared dependencies and available frame checksums without a reference.
  `validate(full=True)` applies the same checks as `decode()` including
  reconstruction and content verification, discarding the result. Raise on
  failure; do not return a success flag for an incomplete check.
- `max_decoded_length` is per target, inclusive, non-negative and not a bool.
  `None` retains the unlimited legacy default. Use finite limits for untrusted
  input. For gzip enforce bounds incrementally, not from the trailer alone.
- `decode_region()` uses a zero-based half-open range, rejects out-of-range
  bounds and decodes and validates the whole frame; its length limit applies
  to the whole sequence. No current codec provides indexed access:
  `build_index()` raises the public `UnsupportedOperationError` (`ValueError`
  subclass). Batch, stream and region support do not imply indexed access.
- `estimate_encoded_size()` validates arguments but does not compress. Its
  codec-specific length-and-framing heuristic may overestimate or
  underestimate, and is not a storage bound. `get_dependencies()` returns
  `get_info().dependencies`, including `None` when unknown.
- Transcoding decodes and then encodes. Source and target references are
  supplied separately, including when both codecs are the same. Batch and
  stream semantics match their encoding counterparts. Keep SeqDB's existing
  conversion path until typed-codec integration is complete.

### 3.2 Sequence types and symbols

Define `Alphabet(IntEnum)` with `AUTO_DETECT = 0` and the following stable
wire values. Each row defines **two** concrete members. The right member
adds exactly `-` to the left member's alphabet.

| Value | Member | Symbols without gap | Value | Gapped member |
| ---: | --- | --- | ---: | --- |
| 1 | `DNA_ACGT` | `acgt` | 11 | `DNA_ACGT_GAPPED` |
| 2 | `DNA_ACGTN` | `acgtn` | 12 | `DNA_ACGTN_GAPPED` |
| 3 | `DNA_IUPAC` | `abcdghkmnrstvwy` | 13 | `DNA_IUPAC_GAPPED` |
| 4 | `RNA_ACGU` | `acgu` | 14 | `RNA_ACGU_GAPPED` |
| 5 | `RNA_ACGUN` | `acgun` | 15 | `RNA_ACGUN_GAPPED` |
| 6 | `RNA_IUPAC` | `abcdghkmnrsuvwy` | 16 | `RNA_IUPAC_GAPPED` |
| 7 | `PROTEIN` | `acdefghiklmnpqrstvwy` | 17 | `PROTEIN_GAPPED` |
| 8 | `PROTEIN_AMBIGUOUS` | `abcdefghijklmnpqrstvwxyz` | 18 | `PROTEIN_AMBIGUOUS_GAPPED` |
| 9 | `PROTEIN_STOP` | `*acdefghiklmnpqrstvwy` | 19 | `PROTEIN_STOP_GAPPED` |
| 10 | `PROTEIN_AMBIGUOUS_STOP` | `*abcdefghijklmnpqrstvwxyz` | 20 | `PROTEIN_AMBIGUOUS_STOP_GAPPED` |
| 21 | `PROTEIN_EXTENDED` | `acdefghiklmnopqrstuvwy` | 25 | `PROTEIN_EXTENDED_GAPPED` |
| 22 | `PROTEIN_EXTENDED_AMBIGUOUS` | `abcdefghijklmnopqrstuvwxyz` | 26 | `PROTEIN_EXTENDED_AMBIGUOUS_GAPPED` |
| 23 | `PROTEIN_EXTENDED_STOP` | `*acdefghiklmnopqrstuvwy` | 27 | `PROTEIN_EXTENDED_STOP_GAPPED` |
| 24 | `PROTEIN_EXTENDED_AMBIGUOUS_STOP` | `*abcdefghijklmnopqrstuvwxyz` | 28 | `PROTEIN_EXTENDED_AMBIGUOUS_STOP_GAPPED` |

Protein policy for this design: the standard 20 residues, plus `b`, `j`,
`x`, `z` for ambiguity/unknown. Each `EXTENDED` variant adds exactly `u`
(selenocysteine) and `o` (pyrrolysine) to its corresponding protein alphabet.
These are distinct residues, not ambiguities. Keep values 1-20 unchanged.
`*` is an allowed symbol, not a terminator. RNA replaces only `t` with `u`.

Build `ALPHABET_SYMBOLS_MAP: Mapping[Alphabet, frozenset[str]]` from the
14 base alphabets and their gapped variants using `frozenset(sorted(symbols))`.
Expose a read-only map. `AUTO_DETECT` is a selector, not an alphabet; exclude
it from the map and never write it to a frame. A frozenset has no ordering:
use `sorted(allowed)` explicitly when generating a stable symbol table. Do
not change existing codec-specific wire symbol orders.

**Resolution rule.** After canonicalization, compute `actual = set(target)`.
For automatic detection, consider every concrete type whose allowed symbols
include `actual`. Minimize `(len(allowed), int(alphabet))`. Cardinality, not
enum order, is primary. This chooses DNA before RNA for ties such as `acg`
or the empty string. `acg-n` selects `DNA_ACGTN_GAPPED`, `acgu` selects
`RNA_ACGU`, `ef*` selects `PROTEIN_STOP`. No match is an error. A string
containing `tu` selects `PROTEIN_EXTENDED`, not DNA or RNA. A nucleotide-only
caller must constrain the input before detection. `o*-` selects
`PROTEIN_EXTENDED_STOP_GAPPED`; `o?` has no match.

Detection identifies a fitting alphabet, not biological origin. For example,
`acgt` may be a peptide; pass `PROTEIN` to retain that declaration. Detect
before checking codec support; never select a larger alphabet just because
the best match is unsupported. Neither the reference nor other batch members
participate in target detection.

### 3.3 Metadata and capabilities

Replace the [SeqInfo named tuple](../../../gen_epix/biocodec/seq/seq_info.py)
with a frozen dataclass. Use immutable nested values. **Every property is
optional**, including compatibility properties. Default every field to `None`.
Distinguish unknown values from known `False`, `0`, `()` and empty content.
Derive redundant values only when their inputs are known.

| `SeqInfo` property | Type | Meaning |
| --- | --- | --- |
| `codec_id` | `CodecId \| None` | Codec enum member; see section 3.6 for the wire values. |
| `codec_version` | `int \| None` | Binary format version, not the library version. |
| `alphabet` | `Alphabet \| None` | Concrete declared type; unknown for untyped legacy frames. |
| `encoded_size` | `int \| None` | Total frame bytes, before Base64. |
| `decoded_size` | `int \| None` | Canonical ASCII byte count; also the sequence length. |
| `shape` | `tuple[int] \| None` | `(decoded_size,)`, including retained gaps and stops. |
| `is_lossless` | `bool \| None` | Exact recovery of canonical input. |
| `seq_hash` | `bytes \| None` | First 16 bytes of SHA-256 of the canonical target. |
| `checksum` | `bytes \| None` | Format-specific integrity value; specify algorithm and coverage per version. |
| `dependencies` | `tuple[bytes, ...] \| None` | Empty for no dependencies, `(ref_seq_hash,)` for a known reference identity. |
| `block_count` | `int \| None` | Number of logical access units; one for current single-sequence frames. |
| `has_index` | `bool \| None` | Whether a region index exists in this frame, initially false. |
| `parameters` | `tuple[tuple[CodecParameter, int \| Enum \| bool], ...] \| None` | Immutable decoder settings ordered by parameter ID; omit settings implied by the version. |
| `ref_based` | `bool \| None` | Whether this particular frame uses a reference. |
| `ref_seq_hash` | `bytes \| None` | First 16 bytes of SHA-256 of the canonical reference if used, otherwise `None`. |

Use the same identity function for both fields:
`hashlib.sha256(canonical_sequence.encode("ascii")).digest()[:16]`.
Hash the lowercase sequence after any requested target gap filtering, including
all retained gaps and stops. Do not include a type, terminator, framing or
reference in the target hash. Take the first 16 **raw bytes**, not 16 hex
characters. For example, `ACGT` canonicalizes to `acgt`, whose identity in
hex is `48752e49fec8b5ae25860bf7c4f4a0f0`. The empty sequence gives
`e3b0c44298fc1c149afbf4c8996fb924`.

Known `ref_seq_hash` implies `ref_based=True`. `ref_based=False` rules out
a reference hash; an unavailable hash alone does not prove reference-free
encoding. A reference-based writer must still record the hash. An empty reference has
a real digest. Preserve `length`, `seq_id` and `ref_seq_id` as read-only
compatibility properties: length equals `decoded_size`, and each UUID is
`UUID(bytes=identity)` for the corresponding present 16-byte value, without
setting UUID version bits. Keep full 32-byte integrity digests internal to
formats that store them. Verify all 32 bytes on decode, including reference
checks, but expose only their first 16 bytes as sequence identities.
Keep `get_seq_info()` and `get_ref_seq_id()` as delegating compatibility
methods during migration. For legacy `get_seq_info()` delegate with
`decode=True` to preserve its previous result. Check tuple unpacking and construction sites before
replacing the named tuple. Checksums and hashes do not authenticate a sender.

`SeqCodecCapability` in `seq_coded_capability.py` is a second frozen dataclass, returned by
`get_capabilities()` from a static `CAPABILITIES` constant on each concrete
class. It describes **what can be encoded**, not what one frame contains.

| Field | Contract |
| --- | --- |
| `codec_id`, `write_version`, `read_versions` | `CodecId`, current integer writer version and frozen set of readable versions. |
| `alphabets` | `frozenset[Alphabet]` of concrete writable types; no selector. |
| `ref_seq_mode` | `RefSeqMode` enum: `FORBIDDEN`, `OPTIONAL` or `REQUIRED`; avoids contradictory booleans. |
| `ref_types` | Frozen set of allowed ungapped reference alphabets; empty for reference-free codecs. |
| `supports_filter_gaps`, `supports_batch`, `is_lossless` | Explicit booleans, initially true for all three codecs. |
| `supports_streaming`, `supports_random_access`, `supports_parallel`, `supports_progressive`, `supports_transcoding` | Boolean guarantees of the public implementation; false until implemented and verified. |

Initial writer capabilities:

| Codec | Target types | Reference mode | Reference types |
| --- | --- | --- | --- |
| `CodecId.GZIP` | All 28 concrete types | `RefSeqMode.FORBIDDEN` | None |
| `CodecId.DNA_COMPACT` | Six ungapped DNA/RNA types | `RefSeqMode.OPTIONAL` | Ungapped DNA/RNA IUPAC |
| `CodecId.JDNA` | All 28 concrete types, plus automatic selection | `RefSeqMode.REQUIRED` | All 14 ungapped types |

These are the target typed-format capabilities. The current untyped gzip
codec accepts all 28 alphabets and preserves retained gaps; DNA-COMPACT and
JDNA currently declare only six ungapped DNA/RNA alphabets. Gzip has no
sequence-format version and the other writers use version 1.

Keep DNA-COMPACT nucleotide-only. JDNA accepts gapped targets without
changing the ungapped reference policy. A supported broad reference alphabet accepts its subsets. The
reference need not fit the target's narrow alphabet.

### 3.4 Shared argument validation

Implement `SeqCodec.validate_encode_args(...)` as a generic static method.
Pass `capabilities`, `sequences`, `ref_seq`, `filter_gaps`, `alphabet`
explicitly. Return prepared `(canonical_bytes, concrete_type)` pairs in
order and the canonical reference bytes or `None`. Every writer consumes
this result directly; no second normalization or algorithm-specific fallback.

1. Check list, element, reference, bool and `Alphabet` types. Reject raw ints
   and bools masquerading as enum values. Check batch support, explicit type
   support, filtering support and reference mode even for an empty batch.
2. Encode as ASCII **before** lowercasing bytes. Reject non-ASCII, whitespace
   and invalid symbols. For targets only, remove `-` iff `filter_gaps=True`
   before testing alphabet membership. Otherwise preserve it for a gapped
   type or reject it. An explicit gapped type remains declared after filtering.
3. Normalize reference case identically for encoding and decoding. Never
   strip reference gaps. Validate against the allowed reference alphabets.
   Use `is None`, not truthiness, to decide whether a reference was supplied.
4. Resolve each target as in section 3.2 or check membership in its explicitly
   requested alphabet. Check the concrete result against `alphabets`. Reject
   unsupported combinations before entering any compressor.
5. Raise `TypeError` for wrong argument types and `ValueError` for invalid
   values or incompatible capabilities. Identify the argument and batch
   position without including sequence contents. Share canonicalization,
   length checks and digest helpers with decoding, not encode-only policy.

### 3.5 Framing and compatibility

Keep codec-specific payloads. Version the metadata needed for new typed
frames; do not infer the original declared type from reconstructed content.

- **DNA-COMPACT and JDNA:** retain `DNAC` and `JDNA` as read signatures for
  version 1 and for the explicit legacy writers only. Start new frames with
  the four-byte `CodecId` from section 3.6, version byte `2` and a concrete
  type byte. Cover these fields with the frame checksum. Reuse existing
  lengths, reference mode and full integrity digests. Freeze version-1
  payload codebooks, parameters and decoding.
  Version the expanded JDNA record representation separately from legacy
  records as described in step 5 below.
- **Gzip:** use a single standard gzip member with a versioned `FEXTRA`
  subfield for typed output. Preserve the required outer `1f 8b` signature;
  this is `CodecId.GZIP`. Do not add a second magic number. Identify typed
  metadata by its subfield identifier and start its data with version byte
  `2` and a concrete type byte. Retain the RFC 1952 little-endian
  extra-field lengths. Specify the two-byte subfield identifier, canonical
  length, integrity digest and header integrity check before coding.
  Keep standard gzip decompression interoperable. Inspect the header and
  trailer without inflating; verify CRC and actual length on full decode.
  Reject duplicate or malformed codec metadata and trailing members for
  typed frames. Never remove retained gaps when decoding typed frames.
- **Legacy inputs:** version-1 nucleotide frames lack a declared type;
  return `alphabet=None`. Untagged gzip has no canonical digest or reliable
  canonical length. By default report known facts such as `encoded_size`
  and `ref_based=False`; leave `decoded_size`, `shape` and `seq_hash`
  unknown. With `decode=True`, normalize case and preserve gaps to fill those
  three fields. SeqDB separately filters gaps. Do not infer a declared
  type from the result. Preserve the legacy combined `acgturyswkmbdhvn`
  alphabet for old reads. Never relabel mixed `t`/`u` nucleotides as protein.
- **Rollout:** deploy compatible readers before changing writers. Keep the
  existing SeqDB wire writers available behind an explicit legacy adapter
  until consumer compatibility is established. SeqDB must reject `u` and
  other non-DNA symbols even when the shared legacy codecs can decode them.
  Do not silently retry failed typed encodes in legacy mode. No bulk rewrite,
  new SeqDB format number or change to stored UUIDs is implied.

### 3.6 Enum and magic number allocation

Use `@unique` on `CodecId(IntEnum)`. The exact member `.name` is the
string identifier (for example `DNA_COMPACT`); `.value` is the unsigned
magic number in file order. Serialize with `codec_id.value.to_bytes(width, "big")`
using two bytes for `GZIP` and four bytes for the custom codecs,
not as text, a native-endian integer or a SeqDB `SeqFormat`. Use enum members
in Python signatures, comparisons and dispatch tables. Legacy readers map
old signatures to the same enum members without changing the original bytes.

Use `RefSeqMode(Enum)` for capability policy, distinct from the per-frame
`ref_based` boolean. Use `CodecParameter(IntEnum)` for decoder setting keys
and specific enums for closed sets of choices. Assign explicit stable values
when these are serialized; never serialize `auto()` ordinals. Keep counts,
versions and lengths numeric, flags boolean, digests binary and sequences
text. Do not introduce enum members for arbitrary user data.

Gzip retains its standard signature for both legacy and typed streams.
Only the custom allocations are consecutive, starting with DNA-COMPACT and JDNA.
The next 20 are successive, unassigned slots, not decodable codecs. Reserve
them in this allocation table only; add a named enum member when assigning
a slot. Reject unknown, reserved, wrong-codec and unsupported-version values.
Never reuse retired numbers or fall back to a legacy reader after recognizing
a malformed typed header.

| Member or reserved slot | Magic number | Location or status |
| --- | --- | --- |
| `GZIP` | `0x1f8b` | Standard gzip bytes `1f 8b` at frame offset 0 |
| `DNA_COMPACT` | `0xaa63bf3e` | Frame offset 0 |
| `JDNA` | `0xaa63bf3f` | Frame offset 0 |
| 01 | `0xaa63bf40` | Reserved |
| 02 | `0xaa63bf41` | Reserved |
| 03 | `0xaa63bf42` | Reserved |
| 04 | `0xaa63bf43` | Reserved |
| 05 | `0xaa63bf44` | Reserved |
| 06 | `0xaa63bf45` | Reserved |
| 07 | `0xaa63bf46` | Reserved |
| 08 | `0xaa63bf47` | Reserved |
| 09 | `0xaa63bf48` | Reserved |
| 10 | `0xaa63bf49` | Reserved |
| 11 | `0xaa63bf4a` | Reserved |
| 12 | `0xaa63bf4b` | Reserved |
| 13 | `0xaa63bf4c` | Reserved |
| 14 | `0xaa63bf4d` | Reserved |
| 15 | `0xaa63bf4e` | Reserved |
| 16 | `0xaa63bf4f` | Reserved |
| 17 | `0xaa63bf50` | Reserved |
| 18 | `0xaa63bf51` | Reserved |
| 19 | `0xaa63bf52` | Reserved |
| 20 | `0xaa63bf53` | Reserved |

#### Signature comparison

Compare bytes in file order. Many codecs have no unique file signature;
check their common containers and synchronization patterns as well. These
are representative signatures, not alternative codec IDs.

| Family | Common formats and distinguishing bytes |
| --- | --- |
| Audio | MP3 `ID3` or 11 sync bits set; AAC ADTS 12 sync bits set; FLAC `fLaC`; Ogg Vorbis/Opus `OggS`; WAV `RIFF`/`RF64`; AIFF `FORM`; MIDI `MThd`. |
| Video | MP4/MOV `ftyp` often at offset 4; Matroska/WebM `1a 45 df a3`; AVI `RIFF`; MPEG-TS sync `47`; MPEG and H.264/H.265 Annex B start codes `00 00 01` or `00 00 00 01`; IVF `DKIF`; FLV `FLV`. |
| Image | JPEG `ff d8 ff`; PNG `89 50 4e 47`; GIF `GIF8`; BMP `BM`; TIFF `II`/`MM`; WebP `RIFF`; AVIF/HEIF `ftyp` at offset 4; JPEG XL `ff 0a` or `00 00 00 0c`; JPEG 2000 `ff 4f` or `00 00 00 0c`. |
| General compression and archives | gzip/BGZF `1f 8b`; zlib DEFLATE commonly `78`; bzip2 `BZh`; XZ `fd 37 7a 58 5a 00`; Zstandard `28 b5 2f fd`; LZ4 frame `04 22 4d 18`; Snappy framed `ff 06 00 00`; ZIP `PK`; 7-Zip `37 7a bc af 27 1c`; RAR `Rar!`. Raw DEFLATE and Brotli have no fixed file magic. |

Checked the custom range against [Apache Tika's MIME rules](https://github.com/apache/tika/blob/main/tika-core/src/main/resources/org/apache/tika/mime/tika-mimetypes.xml)
for explicit leading signatures and probed all 22 custom values with `file`/libmagic
5.48, both alone and followed by a sample version/type and padding. No
recognized format matched. See also the [file signature catalogue](https://en.wikipedia.org/wiki/List_of_file_signatures)
and [RFC 1952](https://www.rfc-editor.org/rfc/rfc1952.html#section-2.3.1.1).
This is a collision screen, not a global reservation. Offset-based signatures
and formats without fixed magic require structural checks; never identify a
valid frame solely by its magic number.

## 4. Seq codec implementation

Execution plan for GPT-6.2 Terra. Complete each gate before moving to the
next dependent step. Do not reimplement the compression algorithms.

1. **Capture the current contract.** Read the [report](report.md), inspect
   [codec exports](../../../gen_epix/biocodec/__init__.py), and inventory
   all callers, including imports, tuple use, test support and performance
   scripts. Record representative legacy frame fixtures with expected
   canonical bytes, UUIDs and reference dependencies before changing writers.
   Include mixed `t`/`u`, empty targets, empty references and gapped gzip.
   Gate: current readers successfully consume the fixtures.
2. **Define the sequence vocabulary.** Add the enum and immutable map under
   `gen_epix/biocodec/seq`, implement deterministic resolution and canonical
   ASCII conversion, add the enums in section 3.6 and export the public types
   from both package levels. Check the 22 custom allocations are consecutive,
   gzip retains its two-byte signature and only assigned values dispatch to readers.
   Gate: 28 concrete alphabets, 14 exact `-` extensions, eight exact `u`/`o`
   extensions and one selector. Verify overlap, empty input, stop, ambiguity,
   mixed `t`/`u` and no-match examples.
3. **Introduce the shared contract.** Refactor `seq_info.py` and `base.py`,
   add `seq_coded_capability.py` and `SeqCodecCapability`, use `RefSeqMode`,
   define immutable capability constants and
   implement the static validation helper and shared 16-byte identity function.
   Verify both identity fields against the section 3.3 vectors, including
   empty versus absent references. Convert existing metadata producers
   and compatibility accessors together. Implement the mandatory methods,
   iterable batch operations and per-sequence stream operations in section
   3.1; migrate callers and tests from the former list-based `encode` and
   `decode` names. Gate: all three classes remain callable without instances,
   validate streams lazily, preserve batch ordering and report capabilities
   that match the actual writer version.
4. **Specify and implement readers first.** Document exact header layouts,
   checksum coverage, legal flags and version dispatch beside the format
   specification. Implement structural inspection, bounded full verification
   and legacy dispatch in `gzip.py`, `dna_compact.py` and `jdna.py`. Keep
   legacy normalization isolated. Gate: legacy fixtures still decode;
   reserved IDs, swapped byte order, unsupported versions, malformed metadata
   and invalid references (including mismatched full digest suffixes) fail
   explicitly. Verify zero payload reconstructions for default inspection
   of every format, including legacy gzip. Check `decode=True` fills missing
   gzip properties in one pass and skips decoding when metadata suffices.
5. **Adapt writers in increasing complexity.** Start with gzip for all types,
   then DNA-COMPACT in both modes, then reference-required JDNA. Route every
   typed writer through `validate_encode_args`. Preserve legacy writer paths.

   **Canonicalize [GzipSeqCodec](../../../gen_epix/biocodec/seq/gzip.py) headers.**
   For both new and normalized gzip output, set `MTIME` to zero (bytes 4-7
   equal `00 00 00 00`). This represents the requested null datetime
   `0000-01-01 00:00:00.000` as [RFC 1952](https://www.rfc-editor.org/rfc/rfc1952.html#section-2.3.1)'s
   "no timestamp" sentinel, not a literal year-zero date. Retain `mtime=0`
   on compression. Clear `FNAME` (`FLG & 0x08 == 0`) and omit the entire
   original filename, including its terminating zero.

   In `normalize_frame()`, check headers even when sequence bytes are already
   canonical. Do not return a frame unchanged if any member has a nonzero
   timestamp or a filename. Preserve typed extra fields and recompute any
   header checksum when rewriting. Read-only inspection and decoding must
   still accept valid legacy headers without changing stored data.
   Verify fresh output and inputs with a timestamp, a filename or both,
   including a canonical sequence requiring only header changes. Assert the
   standard magic, zero `MTIME`, absent filename, unchanged decoded content
   and byte-identical results on repeated normalization.

   **Extend [JDNA](../../../gen_epix/biocodec/seq/jdna.py) to all Alphabets.**
   Keep reference matching and record framing, but use a new version with
   one ASCII byte per literal, substitution or run symbol instead of the
   fixed 16-symbol nibble codebook. Update literal lengths, cost estimates,
   symbol checks and decoding together. Validate reconstructed copies, too.
   Use DNA or RNA complement tables according to the target type, preserving
   gaps; disable reverse-complement anchors, matches and copy records for
   proteins. Reject such records on protein decode. Keep forward matching
   and a literal fallback for every alphabet, including empty references.
   Do not reinterpret old records or change their complement table.

   Gate: round-trip the full alphabet of each of the 28 explicit types
   through JDNA and exercise `AUTO_DETECT` on a heterogeneous batch. Cover
   retained gaps, stops, `u`/`o`, ambiguous residues, literals, substitutions,
   runs, copies, wrong references and invalid record symbols. Confirm old
   JDNA frames remain readable. Across codecs, round trips match canonical
   bytes, standard gzip tools can read typed gzip, declared explicit types
   survive, and content UUIDs agree across compatible codecs.
6. **Integrate SeqDB only after the codec gates pass.** Update
   [BaseSeq](../../../gen_epix/seqdb/domain/model/seq/base.py) and
   [format conversion](../../../gen_epix/seqdb/services/seq/convert_seq_format.py).
   Keep Base64 and `SeqFormat` dispatch outside the codecs. Check optional
   metadata before use: derive missing length and UUID from an already decoded
   sequence or request decoding explicitly when safe. Reject missing required
   reference identity rather than assuming no dependency. Constrain SeqDB
   to `Alphabet.DNA_IUPAC`, filtering gaps before validation; a protein or RNA
   match must not make invalid DNA valid. Preserve ungapped identity,
   gzip normalization, length checks and full verification after reference
   lookup. Keep the model's UUID-returning `get_ref_seq_id()` contract for
   [repository resolution](../../../gen_epix/seqdb/domain/repository/seq.py)
   and [upload verification](../../../gen_epix/seqdb/services/seq/upload_verify_batch.py).
   Do not add repository access to codecs or change authorization phases.
7. **Verify integration and end-to-end behavior.** Extend the existing
   [sample upload scenarios](../../../test/seqdb/integration/upload_samples/)
   with old and new frames. Exercise upload, persistence, retrieval, conversion
   with different references, and export/reimport through the public API.
   Assert canonical sequence, UUID, length and dependency preservation.
   Include a missing or wrong reference, corruption, a length-limit violation
   and a protein-only input rejected by SeqDB. Verify failed requests do not
   leave partially converted data. Compare DICT, copied SA_SQLITE fixtures
   and a disposable migrated SA_SQL database for storage changes.
8. **Release gate.** Run focused codec and SeqDB checks, then the repository
   [verification checklist](../../../AGENTS.md), including client-only imports,
   review gates, advisory checks and relevant end-to-end checks. Compare
   encoded size, encoding/decoding throughput and inspection cost against the
   [existing benchmark](../../../test/biocodec/performance/test_biocodec_performance_seq_codec.py).
   Document compatibility and reader/writer rollout in the [report](report.md).
   Enable new SeqDB writes only after consumers can read them; retain the
   legacy readers and record any unrun checks or unresolved rollout blockers.

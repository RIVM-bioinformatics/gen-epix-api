# LSP-4500 implementation plan

**Status:** Implementation in progress as of 2026-12-25. DNA-COMPACT and its
SeqDB integration are committed on the work branch. JDNA, the shared codec
interface and associated integration are present in the working tree but not
yet committed. JDNA cost selection and its performance validation remain in
progress; divergence handling, minimizers and the final optimization cycle
remain open. The user reviews and commits each increment.

## Goal and scope

Implement reference-free and reference-based DNA-COMPACT modes and a second,
reference-based JDNA codec, and integrate them with SeqDB contigs and uploads.
Preserve the normalized DNA/RNA IUPAC sequence, including `u`, and store
compressed contigs as base64 text. The
[issue record](../LSP-4500.md) contains the original user-supplied description,
acceptance criterion and later decisions.

The supplied [DNA-COMPACT paper](DNA-COMPACT.pdf) and [JDNA paper](JDNA.pdf)
are not complete bitstream specifications. Both codecs use independently
implemented, versioned Gen-EpiX formats, not the original tools' file formats.
The publications do not by themselves grant permission to port source code.

## Design and remaining gates

- **Source and fidelity:** The chosen implementations are independent
  adaptations, not ports of the original tools, and use distinct versioned
  formats. The papers do not grant rights to the original source code.
- **Determinism:** DNA-COMPACT uses integer arithmetic and fixed-point
  probabilities. Decoder-relevant initialization, updates and rounding must
  remain stable; cross-platform decoding still needs independent verification.
  Any native extension or new dependency needs approval.
- **Codec interface:** `SeqCodec` defines class methods for lists of
  sequences: encode, decode and inspect frame metadata.
  `DnaCompactSeqCodec`, `JdnaSeqCodec` and `GzipSeqCodec` implement it; JDNA requires a
  reference even though the shared parameter is optional. Encoding returns
  independent byte frames and decoding returns strings. `get_seq_info` does
  not take a length limit; `decode` accepts a per-frame maximum decoded length.
  `get_ref_seq_id` derives the reference ID from inspected metadata.
- **Format dispatch:** `BaseSeq.SEQ_FORMAT_CODEC_MAP` maps each `SeqFormat`
  to its codec class or `None`. Reference-based frame inspection uses the
  mapped class. `JDNA_REF_BASED_B64` joins the reference-based format set;
  base64 transport and format conversion support JDNA alongside both
  DNA-COMPACT modes and gzip. The public exports include the common interface
  and all three codecs.
- **Codec package:** The codecs live under `gen_epix.biocodec.seq` and are
  exported by `gen_epix.biocodec`. General utilities remain in `gen_epix.util`;
  sequence-specific base64 wrappers have been removed. Client-only imports
  must continue to work without server extras.
- **Gaps:** SeqDB removes target gaps and uses lowercase IUPAC content for
  length and identity, including for the legacy gap-inclusive format IDs.
  Existing gapped stored records would require migration; the user confirmed
  the current databases contain no such records.
- **Reference lifecycle:** `RefSeq` remains independently stored. A
  reference-based frame identifies the reference using the first 128 bits of
  the SHA-256 digest of its normalized sequence; this is the reference's ID.
  Each contig can identify a different reference. A reference can itself be
  reference-based; `BaseSeqRepository.resolve_ref_seqs` resolves and validates
  chains iteratively and rejects missing references and cycles. Do not
  add a `Seq.ref_seq_id` column or a single `SeqForUpload.ref_seq_code`.
  Existing protocol reference codes have a separate purpose and remain intact.
  Do not leak mutable preparation state or accept a wrong reference.
- **Integration boundary:** `Contig` inherits `BaseSeq` and contains the
  sequence format, serialized sequence and sequence-derived hash; `Seq`
  contains contigs. Model-time validation and later upload-time reference lookup
  need an explicit handoff so reference-dependent data is not accepted
  unchecked. Keep authorization in existing command policy phases and storage
  behind repository interfaces. Users prepare DNA-COMPACT-compressed data
  themselves; model construction and upload must not compress it server-side.
  Reference-based contigs may be structurally validated before the reference is
  available, but non-admin upload flows must resolve it and fully validate the
  decoded sequence and contig hash before writing. Direct administrative writes
  do not need additional write-boundary validation.
- **Remaining verification:** Independently generated cross-platform vectors,
  SQL Server parity and the outstanding codec performance work still need
  verification. Do not treat DNA-COMPACT or JDNA metadata inspection as
  decoded-content validation.

## Incremental development steps

1. **Research and specification.** Put the requested cited single-genome
   algorithms comparison in the issue report, including both reference-free
   and reference-based modes, ambiguity support, licensing, speed,
   compression and complexity qualifications.
   
   For DNA-Compact, document the selected modes, source and permissions,
   missing paper details, compatibility target and format contract. Record
   the independent-implementation and compatibility decisions.

2. **Codec core.** Add `DnaCompactSeqCodec` under
   `gen_epix/biocodec/seq`, implementing the agreed reference-free and
   reference-based algorithms and their reversible, versioned representation
   based on the paper. Add the following citation to the class docstring, 
   mentioning that the algorithm was implemented based on the publication:
   `Li P, Wang S, Kim J, Xiong H, Ohno-Machado L, et al. (2013) DNA-COMPACT: `
   `DNA COMpression Based on a Pattern-Aware Contextual Modeling Technique. PLoS`
   `ONE 8(11): e80377. doi:10.1371/journal.pone.0080377`

   In addition, preserve all IUPAC symbols and `u`, normalize to lowercase,
   reject invalid characters, and filter `-` only when requested. Preserve 
   list order and boundaries; validate malformed, truncated and unsupported 
   streams and reference mismatches.

   Add unit tests.

3. **Sequence models and persistence.** Add compressed formats and format
   sets, conversion helpers, and compressed-contig validation. Check decoded
   length and the sequence-derived contig hash. Preserve existing formats and
   backend parity across DICT, SA_SQLITE and SA_SQL. Do not compress uncompressed
   contigs during model construction or upload.

   `DNA_COMPACT_B64` accepts reference-free frames; `DNA_COMPACT_REF_BASED_B64`
   accepts reference-based frames. Both use base64. Model construction fully
   verifies reference-free frames and structurally inspects reference-based
   frames; the embedded length, sequence hash and reference ID remain
   untrusted until decoded. Add `get_ref_seq_id()` to the codec and base
   sequence model and `get_ref_seq_ids()` to `Seq`. Conversion supplies
   `to_ref_seq_id` exactly for a reference-based target and handles
   reference-based sources, including re-encoding with a different reference.
   FASTA discovers references per contig and resolves their dependencies.
   No schema migration is required.

4. **Upload integration.** Resolve embedded reference IDs through the
   sequence service and repository within the active unit of work. Integrate
   the agreed reference-dependent validation handoff; reject missing, inconsistent or
   incorrect references and invalid compressed content explicitly. Extend
   upload integration tests for both modes with sequences of at most 100 bases,
   including failures and existing-format regressions.

5. **Performance evaluation.** Generate the specified deterministic 5 Mb
   reference and 30 derived sequences: each has 10,000 point mutations
   including 100 non-ACGT symbols, 10 insertions and 10 deletions of 1,000
   bases each, and 100 exponentially decreasing contigs of at least 500 bases.
   Verify these counts and lengths. Compare both modes against a
   general-purpose baseline on the same data. Measure compression and
   decompression time and peak memory separately, compressed size and ratio,
   and cold versus reusable-reference preparation/index costs. Produce the
   requested static HTML tables with means and medians; state hardware,
   settings, measurement boundaries and base64/metadata overhead. Do not infer
   performance from published native-tool results.

   Analyse the implementation for possible optimizations. Record the results
   of each improvement step in the report. Stop if less than 1% improvement
   is reached.

   The benchmark now lives in
   [test_biocodec_performance_seq_codec.py](../../../test/biocodec/performance/test_biocodec_performance_seq_codec.py).
   It contains the dataset generator and JDNA workloads; its two DNA-COMPACT
   performance tests are currently skipped. The module-level performance
   marker is currently commented out, and current workload settings differ
   from the original full-scale specification above. Preserve those settings
   unless deliberately changing them; `-m performance` does not select this
   module. The curated suite selects `test/biocodec/unit`, excluding the benchmark
   directory. The comparison and completion of the requested report remain open.

6. **Documentation and delivery.** Update affected documentation and the
   issue report after each coherent item. Run the required validation and
   review the final scoped changes. The user commits each increment after review.
   When separately requested, create one draft PR
   targeting `dev`. No baseline suite was requested; state that none was run.
   Transition LSP-4500 to `In Test` only after a PR exists and only if Jira
   access and the offered transition permit it; otherwise provide a manual
   handoff.

## Verification and acceptance

- Verify normalized round trips for each IUPAC symbol, mixed case, both modes,
  contig boundaries and reference changes. Test invalid input, gap behaviour,
  corrupted/truncated streams, unsupported versions, wrong references, decoded
  lengths and hashes. Use golden vectors across supported environments and
  versions; matching tests are evidence, not a proof for untested platforms.
- Exercise uploads with compressed and uncompressed contigs, embedded reference
  ID and chain resolution, and rejection paths. Verify existing formats continue to work and
  authorization remains in the existing command policy phases.
- Exercise DICT and isolated SA_SQLITE repositories and perform the SA_SQL
  parity check required for persistence changes. Copy tracked SQLite files
  before tests that write to them.
- Run the [repository verification checklist](../../../AGENTS.md#verification-checklist),
  including its review gates and applicable conditional checks. Report each
  required check as run or not run with its result or reason.
- Completion requires both DNA-COMPACT modes and reference-based JDNA in the
  SeqDB sequence service, the requested benchmark report, and all additional
  requirements in the issue record. No user-specified quantitative speed or
  compression target was established; the JDNA section below records separate
  proposed regression gates and an optimization stopping procedure.

## JDNA reference-based sequence compression

This JDNA section retains the implementation brief and progress history.
Its numbered sections are local to JDNA: section 1 summarizes the published
method and section 3 resolves unspecified details for Gen-EpiX. Where they
differ, implement section 3. Do not fetch upstream implementations. Complete
and verify each numbered stage before starting the next; record the last
passing stage, commands, results and outstanding issues.

### Implementation progress

- Stages 3.1-3.4 are implemented. The curated non-E2E suite passed on
  2026-12-24 (8,712 passed, 200 skipped), including the JDNA upload,
  conversion and FASTA cases on DICT and SQLite, with and without HTTP.
  SQL Server parity remains unverified.
- Stage 3.5 has the full benchmark matrix. The original implementation was
  too slow to complete its initial matrix, so, with user approval, the
  original timing baseline uses 512-base difficult inputs and a 50,000-base
  collinear input. The original full matrix remains unavailable.
- Baseline tuning (3.7) preceded adaptive matching. Bounded native searches,
  cached misses and reference windows, chunked extension and literal coding,
  and normalization improved the reduced paired baseline while preserving
  frames. A full optimized matrix passed (15 passed, two DNA-Compact skips).
  Full-matrix paired comparisons of literal packing gained 6.09% and 4.26%;
  chunked decoding gained 2.49% and 9.78%. Window arithmetic, cached `ord`
  and cached reference length were rejected after inconclusive paired trials.
  Timing variability was substantial; the complete 3.7 stopping rule and a
  post-adaptive optimization pass have not been established.
- Adaptive work through 3.6.5 is in progress: sparse forward relocation,
  exact circular and dispersed initial placement, reverse-complement copies,
  and neighborhood-prioritized resynchronization are implemented. The
  15-case matrix passed after each stage. The latest stage's two paired
  combined gains versus stage 3.6.4 were -1.35% and 1.53%; its frame sizes
  were unchanged on that matrix. Compared with the optimized baseline,
  rotation frames decreased from 1,774 to 149 bytes, whole reverse from
  2,740 to 142 bytes, and deletion from 1,310 to 151 bytes. IUPAC and
  highly divergent cases have become slower; investigate during the later
  divergence and optimization work. These are historical results from the
  controlled workloads, not measurements of the current benchmark settings.
- Stage 3.6.6 is in progress: copies, SNPs, `n` runs and packed literals
  now compete on local record-byte costs, with deterministic ties. Pending
  literals include rejected copies and short runs; direct copies and SNPs
  have fast paths. Adjacent-record coalescing and the complete stage
  validation remain to be checked. On a controlled 15-case matrix using
  10,000-base references (5,000,000 for the collinear case), five samples
  and 100 mutations, all round-trips passed. Against stage 3.6.5, IUPAC
  frames decreased from 189 to 180 bytes and median encode throughput was
  282% and 296% in two seven-pair batches; other frames were unchanged
  except smoke, which increased from 10,654 to 10,655 bytes. Collinear
  encode throughput was 97.07% and 97.46%; decode was 99.45% and 94.97%,
  narrowly missing the 95% gate in one batch. The first batch ran concurrently
  with type/lint checks. A separate collinear rerun had encode throughput
  101.27% and 101.01%, and decode throughput 102.89% and 90.98%, despite
  identical frames and unchanged decoder logic; paired ratios varied widely.
  The decode gate therefore remains inconclusive. On the separate reduced
  original-baseline workloads,
  one unpaired run retained 143-byte collinear frames, while rotation fell
  from 245 to 148 bytes, reverse from 290 to 142, contigs from 365 to 285,
  and 10% divergence from 294 to 289. These trials do not establish the
  optimization stopping rule. The user's current larger benchmark settings
  were not changed or measured here.
- Stages 3.6.7 divergence handling and 3.6.8 minimizers/chaining remain
  unimplemented. Initial placement currently
  requires an exact complete contig match; approximate placements fall back
  to ordinary matching. The 5,000,000-base index diagnostic measured about
  21.1 MB for the forward index plus reference copy and 42.1 MB for both
  indexes plus reference copy, although collinear encoding builds neither.
  Each measurement and HTML report remains in the session workspace.
- On a 5,000,000-base collinear reference with two substitutions at the
  beginning, paired batches against the optimized pre-adaptive codec gave
  encode throughput of 101.38% and 102.95%, decode throughput of 104.59%
  and 106.34%, and identical 147-byte frames. Individual paired results varied.
- A prior focused JDNA run passed (71 tests, 98% statement coverage),
  and the final performance matrix passed (15 passed, two skipped). The local
  E2E selection passed (28 passed, nine live tests skipped). The SeqDB upload
  integration selection passed (42 passed, six skipped). The curated non-E2E
  run passed 8,736 tests with 200 skipped. Advisory Pylint still reports
  complexity findings in the codec; SQL Server remains unverified because
  Docker was unavailable.

### 1. Algorithm

Alves et al. (2015), [On-Demand Indexing for Referential Compression of DNA
Sequences](./JDNA.pdf) ([publication](https://doi.org/10.1371/journal.pone.0132460),
pp. 5-9, Figures 3-5), describe JDNA, a lossless compressor for a target
sequence and a separately available reference. Its main contribution is
on-demand indexing (ODI). Instead of building a complete reference index
before compression, it first looks for exact matches near the expected
position. This works best when most of the target follows the reference in
the same order and orientation, with occasional small differences.

#### Matching

Maintain a reference position (RP) and a target position (CP). Handle runs
of `N` separately. Otherwise try the following in order, stopping at the
first successful strategy:

1. **Direct match:** compare the next K symbols at RP and CP.
2. **Single-nucleotide substitution (SNP):** skip one symbol on each side
   and compare the following K symbols. Preserve the skipped target symbol.
3. **Local search:** try K-mer pairs in short windows of width delta on
   both sequences. Different offsets allow the two positions to realign
   after an insertion, deletion or substitution.
4. **On-demand index:** index K-mers in a larger reference window of width
   Delta starting at RP, including the smaller window. Look up the K-mer at
   CP and prefer the occurrence closest to RP, not the globally longest match.

Extend a successful match by direct comparison until the first difference
or boundary. Store intervening target symbols and the reference copy, then
continue from the ends of both matched spans. On failure advance CP by one
and retain the symbol for literal output. No unsuccessful search may lose
target data.

#### What the windows cover

A K-mer is a contiguous substring of exactly K symbols. The window sizes
count **bases**, not candidate start positions. With K=22 and delta=120,
there are 99 possible starts per full local window (offsets 0 through 98).
The first row compares the current target seed with every reference seed;
later rows advance the target seed and restart the reference scan. This
can realign offsets of up to 98 bases in either sequence. The larger
200-base window has 179 starts, but only the current target seed is looked
up. A lookup miss says nothing about the rest of the reference.

The index maps exact seeds to reference positions. Reuse its allocated
storage, not stale entries: clear or invalidate positions when the window
changes. A single first position per key suffices for the forward local
window because all candidates are at or beyond RP. If using hashed keys,
verify the actual symbols and handle collisions. Unlike a full-reference
longest-match search, ODI may deliberately miss a better distant copy.
This saves initial indexing time but can cost compressed bytes. A reusable
index becomes more attractive when many targets share a reference.

#### Encoding, decoding and cost

The publication describes block processing, delta encoding, Huffman coding
with special handling of SNPs, and finally GZIP. Decoding interleaves copies
from the same reference with stored differences. It does not repeat the
search or rebuild the index. The published implementation supports A, C,
G, T and N, with separate handling of FASTA comments.

The original tool reads raw sequence or FASTA. It writes the compressed
sequence blocks together and stores FASTA comments and their line numbers
separately when needed. Its decoder slides a small reference buffer as RP
advances. Gen-EpiX instead receives strings and returns frames; leave FASTA
headers and line wrapping to SeqDB. The caller already holds the reference
string, so index its normalized bytes directly. The published 1 MB buffer
is not a maximum copy length or a memory guarantee for this API.

| Published experimental setting | Value |
| --- | ---: |
| K-mer length | 22 |
| Local search window (delta) | 120 bases |
| Index window (Delta) | 200 bases |
| Compression block | 250 MB |
| Decompression reference window | 1 MB |

These are starting points from human genome experiments, not validated
defaults for SeqDB. The authors report indexing 2.5% of each chromosome
on average. In their single-file experiment the Java implementation
compressed approximately 3 GB to 4.1 MB in about 44 seconds, using about
4 GB of memory (pp. 9, 13). These are not Python performance targets.

For fixed K, a direct or SNP probe costs constant time, excluding match
extension. A failed local search can examine quadratically many pairs in
delta, followed by linear work in Delta to build the local index. With
fixed windows, total matching time is linear in target length but repeated
failures can be expensive. The local index is bounded by the window, not
the reference size. This does not bound the memory occupied by input,
frames or output. Decoding is linear in output and encoded size, apart
from loading and validating the reference.

### 2. Feasibility

**The paper is sufficient for an independent Python implementation of ODI
and a lossless SeqDB codec, not for reproducing JDNA's binary format.**
The [S1 supplement](https://journals.plos.org/plosone/article/file?type=supplementary&id=info:doi/10.1371/journal.pone.0132460.s001)
describes file types, command-line use and JVM settings, not the bit layout.
Define our own match ordering, boundary rules, record encoding, SNP codes,
framing and integrity checks. Interoperability with the Java tool is not
required.

Use the algorithm above without consulting or translating JDNA or FRESCO
source. Cite the authors and document departures from the
paper. The article is CC BY; it reports a Simplified BSD licence for the
software (p. 15). That statement is not independent verification of the
source licence. The plan is to write original code under the repository's
EUPL-1.2 terms, not redistribute upstream code.

Python's standard library provides byte-string comparison and search,
dictionaries, binary packing and GZIP. Start there. The main performance
risks are nested Python loops, repeated searches in divergent regions,
temporary slices, and rebuilding or hashing the same reference for many
contigs. Measure them before introducing native code or dependencies.

| Situation | Why local ODI can struggle | Planned response |
| --- | --- | --- |
| Rearrangements and inversions | The next match is distant or reversed | Sparse global relocation and reverse copies |
| Circular genomes with different origins | The initial offset is wrong and matches cross the reference end | Initial anchoring and split copies |
| Large insertions or deletions | Both local windows can miss the next shared region | Progressively wider resynchronization |
| Unordered or fragmented assemblies | Each contig can start anywhere, in either orientation | Independent anchoring with a shared index |
| Divergent references | Exact long seeds become rare and searches repeatedly fail | Shorter local seeds, cost checks and bounded probing |

At independent substitution rate `1 - p`, an aligned K-mer survives with
probability `p^K`. At 90% identity this is about 10% for K=22 and 28% for
K=12. Shorter seeds also increase chance matches, especially in repeats.
Use them locally and verify every copy. No matching strategy guarantees
good compression against an unrelated reference. **JDNA always requires a
reference.** Unmatched data stays in JDNA literal records; there is no
reference-free mode, embedded standalone codec or automatic format switch.

### 3. Implementation

Implement the following stages successively. First deliver a working ODI
baseline with full IUPAC support, integrate and measure it, then optimize the
baseline before changing one matching strategy at a time. Preserve existing
formats and stored data. Use only JDNA results for JDNA performance decisions.

#### 3.1. Establish the codec contract

Add `JdnaSeqCodec` in `gen_epix/biocodec/seq/jdna.py` and export it from
the same package entry points as [DnaCompactSeqCodec](../../../gen_epix/biocodec/seq/dna_compact.py).
Use the same public class methods, argument names, defaults and return types:

```python
encode(sequences: list[str], ref_seq: str | None = None,
       filter_gaps: bool = False) -> list[bytes]
decode(sequences: list[bytes], ref_seq: str | None = None,
       max_decoded_length: int | None = None) -> list[str]
get_seq_info(encoded_seq: bytes) -> SeqInfo
get_ref_seq_id(encoded_seq: bytes) -> UUID | None
```

- Keep the optional reference parameter for API compatibility, but reject
  a missing reference on encode or decode. Every valid frame identifies a
  reference. Metadata inspection does not require the reference itself.
- Normalize ASCII case to lowercase. Preserve `acgturyswkmbdhvn` exactly,
  including the distinction between `u` and `t`. Ambiguity symbols are
  literal symbols, never wildcards. Reject unsupported characters. Remove
  target dashes only with explicit `filter_gaps=True`; never accept gaps
  in the reference. Losslessness applies to the normalized input.
- Return one independent frame per input, in order, including empty targets.
  Preserve contig boundaries. No frame may depend on a preceding frame.
  Follow existing type and value error conventions and per-frame size limits.
- Separate private matching state, record serialization and frame validation.
  Keep the public class responsible for orchestration. Share immutable
  reference data across a batch, not mutable target positions.
- Use `TypeError` for wrong container, element or flag types, `ValueError`
  for missing references, bad symbols, malformed frames and invalid limits.
  A limit must be `None` or a nonnegative integer other than a boolean.
  Distinguish `None` from `""`: an empty reference has a real digest and
  permits only literal/run output. With a valid reference, an empty list
  returns an empty list. Do not relax stricter SeqDB model constraints.

#### 3.2. Build the baseline encoder and decoder

1. Implement the four published matching stages in order with the published
   K and window sizes. For local search, try target offsets in ascending
   order, then reference offsets in ascending order. Only use complete
   seeds. Extend exact matches, handle `n` runs and retain all leading,
   intervening and trailing literals, including tails shorter than K.
   Ensure progress even after the reference is exhausted.
2. Define a versioned JDNA record stream. Start with forward `COPY` (signed
   delta from the previous reference cursor and positive length), `SNP`
   (one target symbol replacing one reference symbol), `LITERAL` (length
   and symbols) and `RUN` (length and symbol). Start the cursor at zero.
   A copy sets it to the end of the copied span; a SNP advances it by one;
   literals and runs leave it unchanged. Encode lengths and offsets with
   bounded variable-length integers and specify the IUPAC symbol mapping.
   Test the encoder and decoder against documented example records.
3. Start with deterministic GZIP over these records, using a compact SNP
   opcode rather than inventing the original Huffman table. This differs
   from the publication. Evaluate separate Huffman coding only if the JDNA
   results justify its added complexity. Bound block sizes and specify
   cursor state across blocks. Keep block boundaries independent of contig
   boundaries.
4. Give each frame a distinct identifier and version, decoded and payload
   lengths, normalized reference identity, decoded content digest and
   integrity protection for the frame. Use existing SeqDB identity and
   `SeqInfo` conventions. Specify byte order, record boundaries and invalid
   values before persisting frames. Version incompatible changes; retain
   decoding support for any released version.
5. Decode by applying records, never by rerunning the matcher. Validate
   version, reference, declared limits and frame integrity before expansion.
   Bound decompressed record data and output while processing. Reject
   truncated or trailing data, invalid symbols, out-of-range copies, length
   mismatches and incorrect digests. Treat inspected metadata as untrusted
   until full decoding succeeds.

##### Baseline matching pseudocode

The following tie rules, `n` handling and block boundaries are local choices.
Use zero-based byte positions and half-open slices. `T` is the normalized
target, `R` the normalized reference, `c` is CP and `r` is RP. Initialize
both positions to zero per frame. Split the target into consecutive blocks
of at most 250,000,000 bases; `end` is the exclusive end of the current
block. Carry `r` across blocks. Do not reset it after a failed probe.

```text
find_seed(c, r, end):
    equal(i, j) requires i + K <= end and j + K <= len(R)
                    and T[i:i+K] == R[j:j+K]
    if equal(c, r): return (c, r, direct)
    if equal(c+1, r+1): return (c+1, r+1, snp)
    for i from c through min(c+120, end)-K:
        for j from r through min(r+120, len(R))-K:
            if equal(i, j): return (i, j, local)
    if c+K <= end and r+K <= len(R):
        build first-position table for j from r through min(r+200, len(R))-K
        j = lookup T[c:c+K]
        if found: return (c, j, indexed)
    return no match

for each target block:
    pending = c
    while c < end:
        if T[c] == 'n':
            emit literal T[pending:c] if nonempty
            q = end of maximal 'n' run starting at c, capped at end
            emit RUN(q-c, 'n')
            pending = c = q
            continue
        hit = find_seed(c, r, end)
        if no hit:
            c += 1
            continue
        (i, j, kind) = hit
        if kind == snp:
            emit literal T[pending:c] if nonempty
            emit SNP(T[c])
            r += 1
        else:
            emit literal T[pending:i] if nonempty
        n = K
        while i+n < end and j+n < len(R) and T[i+n] == R[j+n]:
            n += 1
        emit COPY(j-r, n)
        r = j+n
        pending = c = i+n
    emit literal T[pending:end] if nonempty
```

An inclusive loop with its upper bound below its start is empty. Never
accept two equal truncated slices as a seed. `n` at the current CP starts
a run; an exact copied span may contain `n`. Neither runs nor literals
consume reference bases. A miss leaves `pending` unchanged. The invariant
is that emitted records reconstruct exactly `T[:pending]` between iterations.
Do not emit a SNP for a final mismatch without a full seed after it.

##### Worked traces

For readability only, set K=3 and `R=acgtacga` in these examples. Each row
starts with cursor zero. `COPY(d,n)` uses a relative offset, not an absolute
position. The production encoder uses K=22. These are baseline decoder
examples; cost-based selection may choose different encoder records.

| Target | Baseline records | Reason |
| --- | --- | --- |
| `acgtacga` | `COPY(0,8)` | Extend through the end |
| `acgaacga` | `COPY(0,3), SNP(a), COPY(0,4)` | SNP consumes reference `t` |
| `acgttacga` | `COPY(0,4), LITERAL(t), COPY(0,4)` | Insertion consumes no reference |
| `acgacga` | `COPY(0,3), COPY(1,4)` | Skip deleted reference `t` |
| `nnacgtacgau` | `RUN(2,n), COPY(0,8), LITERAL(u)` | Leading run and short tail |
| `ur` | `LITERAL(ur)` | Shorter than K |

For an indexed hit with production settings, take `R = a*150 + c*22`
and `T = c*22` (multiplication denotes repetition). The local window has
no match; the larger window yields `COPY(150,22)`. For an empty target
emit no records, but still produce a valid frame.

##### Gen-EpiX JDNA version 1 wire contract

These are project decisions, not the Java file format. Keep the encoder and
decoder independent: only the record stream and reference determine output.

- Frame = fixed header + payload + 32-byte SHA-256 of header and payload.
  Use `struct.Struct(">4sBBQQ32s32s")`: ASCII `JDNA`, version `1`, mode
  `1` (reference-based only), decoded byte count, payload byte count, full
  SHA-256 of normalized target, full SHA-256 of normalized reference. Counts
  are unsigned big-endian 64-bit. Payload length excludes header and checksum.
  Reject unknown values and any discrepancy in total frame length.
- `get_seq_info` validates structure, checksum and frame length without
  inflating. Return `SeqInfo(length=decoded_length, seq_hash=UUID(bytes=target_digest[:16]),
  ref_seq_id=UUID(bytes=reference_digest[:16]))`. `get_ref_seq_id` delegates
  to it. Do not set UUID version bits. Full decoding compares all 32 bytes
  of each digest, not just the UUIDs.
- Payload = one GZIP member over concatenated records, including for zero
  records. Start with compression level 6 and `mtime=0`. Blocks are encoder
  work boundaries, not extra members or decoder-visible markers. End at
  member EOF with exactly the declared output length and no unused data.
- Write nonnegative integers as shortest-form unsigned LEB128: low seven
  bits first, high bit set if another byte follows. Reject overlong forms,
  truncation, more than ten bytes or values exceeding 64 bits. Map signed
  deltas `d` to `2*d` if nonnegative, otherwise `-2*d-1`; decode even `v`
  as `v//2` and odd `v` as `-(v//2)-1`. Require positive record lengths.
- Symbol codes 0 through 15 are the indices in `acgturyswkmbdhvn`.
  A single symbol occupies the low nibble of a byte with high nibble zero.
  Pack literals two per byte, first symbol high, second low; an odd final
  symbol has zero low padding. Reject nonzero padding or reserved bits.

| Opcode (hex) | Fields in order | Action at reference cursor `r` |
| --- | --- | --- |
| `00` COPY | signed delta, length | Set `j=r+delta`, append `R[j:j+length]`, set `r=j+length` |
| `01` SNP | single symbol | Require `r < len(R)`, append symbol, increment `r` |
| `02` LITERAL | length, packed symbols | Append symbols, leave `r` unchanged |
| `03` RUN | length, single symbol | Repeat symbol, leave `r` unchanged |
| `04` COPY_RC | signed delta, length | Same bounds and cursor as COPY, append reverse complement instead |

Define `04` in the decoder before enabling it in stage 3.6. For both copies,
require `0 <= j` and `j+length <= len(R)` before slicing. For example,
`00 00 03 01 00 00 00 04` (hex, before GZIP) is the SNP trace above.
`02 03 04 f0` emits `aun`. Reject unknown opcodes. Check remaining decoded
capacity **before** allocating a run, reading a literal or appending a copy.
Use incremental bounded inflation, e.g. `zlib.decompressobj(wbits=31)`,
not unrestricted whole-payload decompression. Each record produces at least
one symbol and uses at most 21 record bytes per output symbol, so reject
inflation beyond `21 * decoded_length`. Also cap each read to a small chunk
and apply the caller's decoded length limit before inflation. Validate GZIP
EOF, checksum, complete records and target digest before returning output.

#### 3.3. Integrate the new format throughout SeqDB

1. In [enum.py](../../../gen_epix/seqdb/domain/enum.py), append
   `SeqFormat.JDNA_REF_BASED_B64` using the next unused value (currently 9).
   Add it to `SeqFormatSet.REF_BASED`, not to reference-free, gap-supporting,
   GZIP-only or DNA-Compact-specific sets. Do not renumber existing values.
2. Handle strict base64 transport in the sequence model and conversion service.
   In [BaseSeq](../../../gen_epix/seqdb/domain/model/seq/base.py), dispatch
   frame inspection, reference ID extraction, validation and nucleotide
   decoding by format. Verify derived contig and reference models retain
   their length, identity and content checks.
3. Trace reference resolution through the sequence command, repository,
   upload verification and FASTA paths. Reuse format-set handling where
   sufficient. Resolve chained and mixed-format references, reject missing
   references and cycles, and validate decoded content before persistence.
   Keep repository access and authorization in their existing layers.
4. Update [convert_seq_format.py](../../../gen_epix/seqdb/services/seq/convert_seq_format.py)
   for JDNA as source and destination, including changing the reference
   without changing the format. Require a destination reference exactly
   when the destination is reference-based. Apply the current ungapped
   normalization rule.
5. Check serialized enum values, database constraints, client exports,
   OpenAPI and documented format lists. Migrate only where storage requires
   it. Verify equivalent upload, read, conversion and FASTA behavior on
   `DICT`, `SA_SQLITE` and `SA_SQL`, including existing stored formats.

#### 3.4. Update upload and end-to-end verification

In [test_seqdb_sample_upload.py](../../../test/seqdb/integration/upload_samples/test_seqdb_sample_upload.py),
replace `DnaCompactSeqCodec` with `JdnaSeqCodec` in
`test_reference_based_upload_conversion_and_fasta` and use the JDNA enum
for its nested reference, target, conversions and invalid frames. Replace
the private DNA-Compact header offset with a JDNA-specific corruption case
that exercises the intended validation. Flip a byte of the declared target
digest, recompute the outer frame checksum, and verify that inspection
succeeds but full upload fails without storing the sample. Separately use a
valid frame for a reference absent from the repository. Keep unrelated reference-free tests
intact; JDNA cannot replace a reference-free codec.

Extend the all-format IUPAC upload and conversion checks and their helper
dispatch. Verify normalized content, hashes, lengths, reference IDs, contig
order and FASTA output. Exercise wrong, missing and cyclic references,
malformed frames, rejected uploads without partial persistence, and successful
reference changes. Through the existing SeqDB API flow, upload a reference
and multiple JDNA contigs, retrieve them, convert and retrieve again. Confirm
the client and server agree on the new enum and the output is unchanged.

#### 3.5. Establish the JDNA-only SeqCodec performance baseline

The renamed [SeqCodec benchmark](../../../test/biocodec/performance/test_biocodec_performance_seq_codec.py)
replaces the former DNA-COMPACT-specific file. Keep both
DNA-Compact performance cases explicitly skipped with a reason. Do not run
them, use historical results as baselines or publish comparative numbers.
The benchmark currently has reference-based JDNA cases, but its performance
marker is commented out. Restore the marker before using marker-based
selection or relying on exclusion from the curated suite; its present
configuration must not be changed without considering the user's edits.

- Preserve the seeded generator and small smoke workload. Add a repeatable
  larger workload and isolated cases for collinear targets, rotations,
  inversions, moved blocks, large indels, shuffled short contigs, repeats,
  all IUPAC symbols and increasing divergence. Keep input generation outside
  timed sections. Assert exact normalized round-trips for every case.
- Keep the timestamped Pyinstrument HTML report. Change completion tracking
  to expect the enabled JDNA cases only. Skipped modes must not mark a
  successful run partial; interrupted or failed JDNA runs must remain partial.
- Record configuration, seed, environment, input bases, total frame bytes
  including headers, bits per base, encode/decode throughput and peak memory.
  Report cold index construction separately from reuse within a batch.
  Use repeated unprofiled timings for comparisons and profiling for diagnosis.
  Distinguish binary frames from base64 transport overhead.
- Once the marker and workload settings are explicitly resolved, run
  `uv run pytest -m performance -s test/biocodec/performance/test_biocodec_performance_seq_codec.py`.
  Check that both DNA-Compact cases are skipped and all enabled cases pass.
  Save the baseline JDNA results before changing the search strategy.
- For a reproducible initial matrix use seed 4500 and the existing 10,000-base
  smoke fixture. Add a 5,000,000-base collinear reference, then use fixed
  10,000-base inputs for the difficult cases: rotate by 3,701, reverse
  complement the whole sequence or its middle half, swap nonadjacent
  quarters, insert or delete 1,000 bases, shuffle ten equal contigs, and
  substitute 1%, 5%, 10% and 20% of positions with different bases. Include
  a periodic reference and a target containing every IUPAC symbol. Generate
  each case independently from its fixed seed. Report both total frame bytes
  and `8 * total_frame_bytes / total_target_bases` for nonempty workloads.

#### 3.6. Add adaptive matching successively

After **each** step, rerun the same JDNA workloads, inspect the report and
record the change against both the preceding step and the original JDNA
baseline. Keep direct and SNP matching cheap. The following parameters are
experimental, not published JDNA defaults.

1. **Sparse global relocation.** Build an index lazily after sustained local
   failure. Initially sample a 19-mer every 64 reference positions. Scan
   consecutive target positions when seeking anchors so different sampling
   phases do not prevent a match. Retain at most eight occurrences per key
   and examine at most eight candidates per lookup. Prefer rare anchors,
   verify actual symbols, extend promising matches and resume local ODI at
   the new position. Reuse the index across contigs in the same call.
   Measure construction time and actual Python memory, not packed estimates.
2. **Initial anchoring and circular origins.** Try position zero first.
   On failure, use several early anchors to infer the starting offset.
   Verify it and allow matching across the reference end using two bounded
   copies rather than duplicating the reference. Preserve the target origin.
   Check that an exact rotation of a sufficiently long unique sequence can
   be represented by two copies, even when a boundary fragment is short.
3. **Inversions.** Index canonical forward/reverse-complement seeds and
   retain orientation. Add `COPY_RC` for a bounded reference span, specifying
   cursor advancement and a deterministic IUPAC complement table. Verify
   the exact reconstructed target before accepting a copy; encode exceptions
   literally, never silently converting `u` to `t`. Check whole-sequence
   reverse complements and internal inversions.
4. **Independent contig placement.** Reset positions and orientation for
   each contig. Vote on offset and strand using several dispersed anchors,
   verify the winning candidate and keep original output order. Handle
   short contigs with ordinary JDNA literals when copying costs more. Use
   the single supplied reference per API call; never concatenate unrelated
   references or allow copies across reference-contig boundaries.
5. **Large-indel resynchronization.** After local failure, probe progressively
   wider neighborhoods (initially 1,024, 8,192 and 65,536 bases) before
   unrestricted relocation. Reuse the sparse index. Search ahead on the
   target as well as the reference. Emit skipped target symbols as literals
   or runs and represent skipped reference symbols by the next copy offset.
   Avoid repeating the full failed search at every inserted base.
6. **Cost-based selection.** Compare estimated encoded sizes of copies,
   SNPs, runs and literals, including offset, length, opcode and literal
   packing costs. Prefer cheaper representations and deterministic ties.
   Coalesce adjacent compatible records. Check final compressed frame sizes:
   local record costs do not predict GZIP output exactly.
7. **Divergence handling.** After repeated long-seed failures, try K=16
   and then K=12 in bounded local windows. Keep longer global anchors.
   Track recent match yield, reduce expensive probes in poor regions and
   periodically retry anchoring. Restore normal matching after recovery.
   Keep all intervening symbols in the reference-bound JDNA stream.
8. **Minimizers and anchor chaining.** Implement deterministic sliding-window
   [minimizers](https://doi.org/10.1093/bioinformatics/bth408) as an
   alternative to fixed-stride sampling. Apply the same selection and tie
   rules on both sides. Group nearby anchors that agree on orientation
   and relative displacement, allowing bounded indel drift. Cap candidate
   work in repeats. Measure against fixed-stride JDNA before choosing the
   default. Keep all search choices out of the decoder.

##### Deterministic starting rules for the adaptive stages

Use these defaults to remove dependencies on outside descriptions. Tune
encoder-only thresholds from measurements; do not change decoding semantics.

- Run the ordinary direct/SNP path first. On a failed initial alignment
  or four consecutive failed local searches, permit lazy index construction.
  For a forward seed at target `i` and reference `j`, the proposed reference
  start of the contig is `j-i`; for a reverse seed it is `j+K-1+i`
  (the coordinate of the first target base). Count support by distinct
  target positions. Prefer more support, then longer verified matches,
  smaller absolute displacement, forward strand and lower reference start.
  Do not discard unmatched prefixes when an anchor starts after CP.
- For a circular candidate with nonempty reference length `m`, reduce
  projected coordinates modulo `m`. Verify both sides of the wrap before
  emitting split copies. Never apply modulo to an empty reference or let
  the decoder implicitly wrap a malformed copy. No new public flag is needed:
  each emitted span is an independently verified in-bounds copy.
- Reverse the reference span and complement `a:t`, `c:g`, `r:y`, `k:m`,
  `b:v`, `d:h` in both directions; `s`, `w`, `n` map to themselves and
  `u` maps to `a`. This last rule is not invertible. Use forward-only seeds
  containing `u` and verify reverse copies by transforming the reference,
  never by assuming double complementation restores the target. Track the
  expected next reverse search position separately from the record cursor:
  after copying `[j,j+n)` in reverse, search toward `j-1`, but compute the
  next record delta from `j+n`. Encode reverse-strand mismatches literally.
- For minimizers, encode each 19-mer as a big-endian sequence of four-bit
  symbol codes. Use the smaller forward/reverse key where eligible. In each
  window of 127 successive keys select the smallest key, breaking ties by
  leftmost position; emit a selected position only when it changes. Use one
  shortened window for fewer keys and none for sequences shorter than 19.
  Do not use Python's randomized string hash for ordering. Chain anchors in
  increasing target order with increasing forward or decreasing reverse
  reference positions. Initially allow drift of up to 16 bases between
  successive target and oriented reference distances. Compare at most eight
  predecessor candidates per anchor and verify the proposed spans directly.
- After four consecutive full-seed failures, try the shorter local seeds.
  After another four failures, probe every 64 target bases while accumulating
  literals. Resume ordinary probing on a verified hit. Never skip encoding
  the intervening symbols. Bound searches by actual sequence ends and avoid
  probing the same range repeatedly when widening windows.

#### 3.7. Optimize from the performance reports

Use a repeated cycle: identify the dominant measured cost, make one focused
change, rerun correctness checks and the same performance cases, then record
the result and retain or revert that optimization. Start with the baseline
report and repeat after the adaptive stages. Do not assume the following
changes are beneficial without measurements:

- If local indexing or nested comparisons dominate, evaluate bounded
  `bytes.find()` in the small reference window instead of building a
  temporary table. Preserve candidate order and exact matching.
- If extension dominates, compare larger byte spans before locating the
  first differing symbol. If allocations dominate, avoid repeated slices,
  reuse buffers and pack index entries more compactly.
- If reference preparation dominates, normalize, hash and index once per
  batch. If divergent regions dominate, tune probe spacing, candidate caps
  and window growth. If serialization dominates, profile record packing
  and GZIP settings separately from matching.

Proposed regression gates for highly similar collinear inputs are at least
90% of baseline JDNA encode throughput, at least 95% of decode throughput
and at most 102% of baseline frame bytes. Report exceptions and timing
variability rather than masking regressions with averages. For difficult
inputs report per-scenario time, size and memory changes. Require lossless
round-trips everywhere and cross-platform decoding of retained frames.

**Stopping rule: stop when no further candidate optimization can be found
that improves performance by at least 1%.** Apply this to performance tuning,
not as permission to omit required features in sections 3.1-3.6.

1. Use the last accepted JDNA implementation as the comparison point for
   each candidate. Keep the original baseline separately for regression
   gates. Freeze the workload matrix, repetitions, machine, interpreter and
   settings. Time the same amount of work in both versions, including
   reference preparation once per cold batch. Exclude data generation,
   assertions, profiling, memory tracing and report writing.
2. Warm up both versions, then run at least seven paired, unprofiled trials
   alternating execution order. For each trial sum encode and decode times
   across the fixed matrix. With equal input sizes, the combined throughput
   gain is `100 * (previous_seconds / candidate_seconds - 1)`. Use the median
   of paired gains. A gain of exactly 1% qualifies; do not round up.
3. Confirm a qualifying gain in a second independent batch. Retain the
   candidate only if both medians reach 1%, all round-trips pass and the
   regression gates hold. Report encode and decode separately as well.
   Reject inconclusive gains, undo only the candidate change and try the
   next distinct bottleneck. A single failed attempt is not a stopping point.
4. After each accepted change, refresh the profile and candidate list.
   Stop after a complete pass over remaining plausible report-backed
   candidates yields no qualifying gain and the profile suggests no new
   candidate. Record the final measurements, rejected candidates and stop
   reason. If measurements are blocked, report that rather than claiming
   the threshold was reached.

Finish by rerunning the SeqDB integration and applicable end-to-end checks,
backend parity and client-install checks, repository review gates and
advisory checks. Record the selected parameters, measured trade-offs and
remaining bottlenecks. Keep performance runs separate from the curated
non-performance suite.
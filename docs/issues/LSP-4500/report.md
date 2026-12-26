# LSP-4500 implementation report

The `DNAC` and `JDNA` wire signatures described below have been superseded.
See [biocodec_report.md](biocodec_report.md) for the current format and status.

## Status

As of 2026-12-25, implementation is in progress. DNA-COMPACT and its
SeqDB integration are committed on the work branch; JDNA and the shared
codec interface are in the working tree and not yet committed.
`DnaCompactSeqCodec` implements reference-free and reference-based frames;
`JdnaSeqCodec` implements a second, reference-based format. SeqDB supports
base64-encoded contigs in all three modes, reference lookup, FASTA retrieval
and format conversion. Reference-dependent upload validation decodes content
before persistence. The user requested a Python-only implementation, with a
possible later Rust port, and reviews and commits each step.

The earlier DNA-COMPACT reference-based increment had DICT and SQLite coverage, including
non-admin upload, chained references, missing references, forged digests, FASTA,
and conversion via HTTP. Its curated non-E2E suite passed with 8,634 tests and
183 skips. Authorization remains in the existing command policy phases. SQL
Server parity and cross-platform decoding remain unverified.

The [SeqCodec benchmark](../../../test/biocodec/performance/test_biocodec_performance_seq_codec.py)
currently uses a 1,000,000-base reference, five generated sequences and ten
contigs per sequence; the original 5,000,000-base, 30-sequence settings remain
commented out. Its two DNA-COMPACT cases are explicitly skipped, and the
module-level performance marker is commented out, so marker-based selection
does not select the module. The curated suite selects the codec unit folder,
not the benchmark folder. The JDNA cases report
timings, frame and base64 sizes, compression percentage, memory and index
costs; profiling produces a timestamped HTML report. The requested full
benchmark comparison and final optimization remain outstanding.

The sequence API uses the refactored codec method and helper names. Validation
retains compressed frames, derives omitted sequence IDs, and rejects malformed
base64 and unsupported conversion formats.

The [implementation plan](plan.md) and [issue record](../LSP-4500.md) contain
the requested scope. The user-supplied [DNA-COMPACT paper](DNA-COMPACT.pdf) is
the source for the independent DNA-COMPACT implementation; JDNA is based on
the [JDNA paper](JDNA.pdf). The user subsequently chose the
`DnaCompactSeqCodec` name. The decisions below supersede conflicting class-name,
source-port and compatibility gates in the issue record.

## Shared codec and JDNA changes

`SeqCodec` in [base.py](../../../gen_epix/biocodec/seq/base.py) defines
the common class-method interface. All codecs provide `encode`, `decode`,
`get_seq_info` and `get_ref_seq_id`; the decoded-length limit is a `decode`
argument, not a `get_seq_info` argument. DNA-COMPACT and JDNA metadata
inspection checks framing without verifying decoded content; gzip inspection
decompresses the sequence. JDNA requires a reference, including for
empty target lists; an empty reference is distinct from a missing one.

`BaseSeq.SEQ_FORMAT_CODEC_MAP` in [base.py](../../../gen_epix/seqdb/domain/model/seq/base.py)
maps each sequence format to a codec class or `None`, and dispatches
reference-based frame inspection. `JDNA_REF_BASED_B64` is a reference-based
format. Base64 transport, conversion, upload and FASTA paths reuse the
existing per-contig reference lifecycle, including chained references and
cycle detection. The codecs now live in `gen_epix.biocodec`; the former sequence
base64 utility wrappers were removed. The sequence service selects a codec for
conversion, while sequence models decode frames for validation.

`GzipSeqCodec` provides the same interface using standard gzip streams.
SeqDB normalizes plain and compressed DNA to lowercase, removes alignment gaps
and computes length and identity from the ungapped sequence. The legacy
gap-inclusive format identifiers remain, but no longer preserve gaps. Existing
gapped database records would need migration; the user confirmed the current
databases contain none.

JDNA uses a Gen-EpiX-specific versioned frame rather than the original JDNA
file format. It preserves normalized IUPAC symbols and `u`, uses GZIP-packed
records, and checks reference and decoded-sequence digests. Its encoder adds
lazy sparse relocation, exact circular placement, reverse-complement copies,
large-indel resynchronization and partial cost-based record selection.
Checksums and digests do not authenticate the frame. The detailed frame
contract, historical measurements and outstanding adaptive stages are in the
[JDNA plan](plan.md#jdna-reference-based-sequence-compression).

On 2026-12-24, focused JDNA tests passed 80 cases with 98% statement coverage.
In a controlled 15-case comparison, the pre- and post-class-refactor encoders
produced identical frames and each decoded the other's output. The cost-based
stage is not complete: record coalescing and its performance gate remain to be
validated; divergence handling, minimizers and the post-adaptive optimization
cycle remain open. See the plan for workload sizes and timing variability.

## Context-model profiling: 10,000-base reference

The 2026-12-23 Pyinstrument report `193644_560602` recorded 136.70 s of
wall time. Prediction and updates represented 63.42% and 27.50% of the
resampled call tree respectively. Slot calculation (12.30%) is included
in prediction. The resampled tree totals 141.75 s, so the table uses the
HTML report's `session.duration`, not a sum of sampled frames.

Both round-trip tests ran together under CPython 3.14.7 with five 10,000-base
samples of ten contigs each. Times include generation and profiling, not HTML
rendering. Each row averages two runs; savings are relative to the preceding
retained row, calculated before rounding. Report suffixes identify local files
in `tmp` named `test_util_performance_seq_codec_dna_compact.report.20261223_*.html`.

| Change | Report suffixes | Runs (s) | Mean (s) | Saved (s) | Reduction |
|---|---|---:|---:|---:|---:|
| `bb20176e` baseline | `200014_805546`, `200724_129366` | 114.42, 139.61 | 127.02 | — | — |
| Precompute bounded run features and specialize count and recency calculations | `200230_191652`, `200454_711730` | 118.19, 132.38 | 125.28 | 1.73 | 1.37% |
| Fold all slots in one call per bit, omitting high shifts for short masks | `200949_476235`, `201149_378242` | 123.03, 116.49 | 119.76 | 5.52 | 4.41% |
| Skip zero features in the weight loop (reverted) | `201436_015120`, `201733_364275` | 150.99, 169.70 | 160.34 | -40.58 | -33.89% |

The baseline runs bracketed the first experiment. The retained changes saved
7.26 s (5.71%) versus their mean, or 16.94 s (12.39%) versus the supplied
single report. Run-to-run variation exceeds the measured gains; these are
observations, not a reliable estimate for larger workloads. The third change
missed the plan's 1% threshold, so it was reverted and experiments stopped.

An independent unprofiled check alternated the baseline and final codec order
by sample, timing encode and decode only. Reference-free time changed from
71.98 to 57.99 s and reference-based from 15.91 to 13.34 s, saving 16.56 s
(18.84%) overall in that run. All 100 frames matched byte for byte. Neither
the public API nor the version 1 format changed.

## Earlier context-model profiling: 1,000-base reference

The supplied Pyinstrument profile recorded 45.03 s for reference-free and
10.44 s for reference-based round trips; context prediction accounted for
32.63 s and updates for 20.00 s across both tests. That benchmark used
the reduced configuration in the test module: a 1,000-base reference,
5 samples and 2 contigs per sample. It is not a full-scale benchmark.

Each comparison below uses the mean of two successive profile runs with
CPython 3.14.7 on the same machine and the same reduced data. Times are the
sum of the two test call durations, including profiling and data generation;
HTML rendering is excluded. No other benchmark was run concurrently. Timing
variation is substantial, so the reductions are indicative rather than a
statistical guarantee.

| Step | Change | Before | After | Time reduction |
|---|---|---:|---:|---:|
| 1 | Fold context slots with successive XOR shifts | 29.19 s | 27.68 s | 1.51 s (5.2%) |
| 2 | Clamp prediction features with conditional comparisons | 27.68 s | 23.20 s | 4.48 s (16.2%) |
| 3 | Clamp updated weights with conditional comparisons | 23.20 s | 20.39 s | 2.81 s (12.1%) |
| 4 | Use a signed shift for weight adjustment | 20.39 s | 19.24 s | 1.15 s (5.6%) |
| 5 | Use a C-level map for the weighted sum | 19.24 s | 15.23 s | 4.01 s (20.8%) |
| 6 | Cache prediction model fields locally (rejected) | 15.23 s | 17.15 s | -1.92 s (-12.6%) |

For step 1, reference-free means changed from 23.22 s to 21.72 s, and
reference-based means from 5.97 s to 5.96 s. The profiled inclusive slot
calculation changed from 3.68 s to 1.75 s. All 175 codec unit tests passed,
and aggregate digests of the encoded frames for both benchmark modes matched
the pre-change frames exactly. After step 2, reference-free averaged 18.00 s
and reference-based 5.20 s; prediction time fell from 15.59 s to 11.16 s.
The same unit tests and encoded-frame digest comparisons passed.
After step 3, reference-free averaged 15.98 s and reference-based 4.41 s;
context update time fell from 10.70 s to 6.87 s. All 183 codec unit tests
passed, including clamp-boundary checks, and both frame digests still matched.
After step 4, reference-free averaged 15.06 s and reference-based 4.19 s;
context update time fell from 6.87 s to 4.45 s. All 189 codec unit tests
passed, including signed rounding checks, and frame digests still matched.
After step 5, reference-free averaged 12.03 s and reference-based 3.20 s.
All 189 codec unit tests passed and the frame digests still matched.
Step 6 did not meet the 1% improvement threshold and was reverted. Due to
timing variability, this result does not establish that field caching is
intrinsically slower.

## Algorithm comparison

Reference-free methods use the target sequence alone. Reference-based methods
also require an independently stored reference for decompression. Results
below are reported native-tool measurements, not predictions for a Python
implementation. Unknown properties are marked unverified rather than inferred.

| Algorithm and publication | Reference | Full IUPAC including U | Code and license | Reported compression | Speed and conditions | Time / memory complexity | Approach |
|---|---|---|---|---|---|---|---|
| GraSS, [Roy et al. (2025)](https://doi.org/10.1093/bfgp/elae050) | No | Yes, per paper | [Official repository](https://github.com/AnshuOishik/GraSS); GPL-3.0 | *E. coli* EsCo: 4.07:1, approximately 1.97 bpb calculated as 8/4.07 | 2.91 s for EsCo; AWS Xeon E5-2643 v3; thread count unverified | Unverified / unverified | Separates auxiliary symbols and uses grammatical, statistical and substitution rules followed by block-sorting compression. |
| GeCo2, [Pratas et al. (2019)](https://doi.org/10.1007/978-3-030-23873-5_17) | No | No; [encoder](https://github.com/cobilab/geco2/blob/master/src/geco2.c) discards non-uppercase A/C/G/T | [Official repository](https://github.com/cobilab/geco2); GPL-3.0, with a conflicting research-only notice in its [arithmetic-coder file](https://github.com/cobilab/geco2/blob/master/src/arith.c) | EsCo: 4.23:1, approximately 1.89 bpb calculated as 8/4.23 | 2.93 s in the [GraSS comparison](https://pmc.ncbi.nlm.nih.gov/articles/PMC11735755/), on the same AWS machine; thread count unverified | Unverified / unverified, model-dependent | Mixes context and substitution-tolerant models, followed by arithmetic coding. |
| GeCo2, [Pratas et al. (2019)](https://doi.org/10.1007/978-3-030-23873-5_17) | Yes | No, as above | [Official repository](https://github.com/cobilab/geco2); license qualification as above | Chimpanzee chromosomes against human reference: 4.02% of input in conditional mode, approximately 0.322 bpb calculated as 8 x 0.0402 | [374 kB/s](https://pmc.ncbi.nlm.nih.gov/articles/PMC7657843/); hardware, threads and reference-preparation inclusion unverified | Unverified / unverified, model-dependent | Combines models trained on the reference and target. |
| GeCo3, [Silva et al. (2020)](https://doi.org/10.1093/gigascience/giaa119) | No | No; [encoder](https://github.com/cobilab/geco3/blob/master/src/geco3.c) discards non-uppercase A/C/G/T | [Official repository](https://github.com/cobilab/geco3); GPL-3.0, with a conflicting research-only notice in its [arithmetic-coder file](https://github.com/cobilab/geco3/blob/master/src/arith.c) | EsCo: 4.24:1, approximately 1.89 bpb calculated as 8/4.24 | 19.24 s in the [GraSS comparison](https://pmc.ncbi.nlm.nih.gov/articles/PMC11735755/), on the same AWS machine; thread count unverified | Unverified / fixed-model memory described as independent of sequence length; formal bound unverified | A neural network mixes context-model predictions. |
| GeCo3, [Silva et al. (2020)](https://doi.org/10.1093/gigascience/giaa119) | Yes | No, as above | [Official repository](https://github.com/cobilab/geco3); license qualification as above | Chimpanzee chromosomes against human reference: 3.52% of input in conditional mode, approximately 0.282 bpb calculated as 8 x 0.0352 | [224 kB/s](https://pmc.ncbi.nlm.nih.gov/articles/PMC7657843/); hardware, threads and reference-preparation inclusion unverified | Unverified / unverified | Neural mixing of reference-trained and target-trained models. |
| DNA-COMPACT, [Li et al. (2013)](https://doi.org/10.1371/journal.pone.0080377) | No | Unverified for the entire required alphabet | Implementation based on the paper only | Mean across five bacterial sequences: 1.7204 bpb, published | Throughput unverified; Xeon 3.6 GHz, 96 GB; thread count unverified | Unverified / unverified | First-pass repeat matching followed by pattern-aware context modelling and arithmetic coding. |
| DNA-COMPACT, [Li et al. (2013)](https://doi.org/10.1371/journal.pone.0080377) | Yes | Unverified for the entire required alphabet | Implementation based on the paper only | Korean human genome against another Korean reference: 15.8 MB, reported 189:1; bpb unverified because source-size reporting differs | Throughput and indexing inclusion unverified; same machine | Unverified / unverified | Reference-relative matching followed by contextual encoding. |
| JDNA, [Alves et al. (2015)](https://doi.org/10.1371/journal.pone.0132460) | Yes | No; [documentation](https://github.com/fernandoblalves/jdna) describes A/C/G/T/N | [Repository](https://github.com/fernandoblalves/jdna); paper states BSD Simplified, but usable source permissions remain unverified | Human HG00173: approximately 3 GB to 4.1 MB; bpb unverified | Approximately 44 s for the genome, single-threaded Xeon E5520, including on-demand indexing; throughput unverified | Unverified / unverified | Searches locally and builds reference indexes on demand. |
| FRESCO, [Wandelt and Leser (2013)](https://doi.org/10.1109/TCBB.2013.122) | Yes | Unverified | [Official repository](https://github.com/hubsw/FRESCO); port permissions unverified | Human chromosome comparison; individual compressed size and bpb unverified | 36.08 s/chromosome average including indexing versus JDNA 4.28 s, on the same E5520 machine; threads and throughput unverified, as reported by [Alves et al.](https://doi.org/10.1371/journal.pone.0132460) | Matching worst case unverified / fixed-k index space inferred O(reference length), total memory unverified | Indexes reference k-mers and encodes matches. |

The EsCo results are from the [GraSS paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC11735755/).
The reference-based GeCo measurements aggregate independently compressed
chromosome pairs. Datasets, hardware and measured phases differ, so numbers
from different studies must not be ranked as directly comparable. GeCo3 also
[warns](https://github.com/cobilab/geco3) that floating-point differences
between builds can prevent decoding.

The paper reports DNA-COMPACT preserving a 21-symbol alphabet in one
reference-based experiment, but that does not establish support for all
required IUPAC symbols, especially `u`. GraSS explicitly supports the full
alphabet but is reference-free. JDNA is a reference-based candidate requiring
an ambiguity-preserving adaptation; neither JDNA nor the original DNA-COMPACT
tool is verified here to preserve the entire required alphabet as-is. The
independent implementation's IUPAC preservation is covered by unit tests.

## DNA-COMPACT research and open gates

- The [paper](https://doi.org/10.1371/journal.pone.0080377) describes
  reference-free repeat matching and reference-based rLZ matching, followed by
  context models, logistic model mixing and arithmetic coding. It specifies
  several model contexts and benchmark parameters, but does not fully specify
  the model lookup tables and updates, mixing initialization, arithmetic
  bitstream, framing, and decoder. Some reference-free experiments use dnaX.
- The article describes supplementary File S1 as containing a logistic
  regression diagram, the sparse-context selection diagram and supplementary
  results. It has not been assessed and is not an implementation source.
- The Python implementation is based on the paper only, with explicit
  choices where its description is incomplete. Compatibility with the original
  tool is not required. The user requested code TODOs explaining those gaps
  and best-guess implementations.
- The versioned format specifies mode, parameters, decoded length, integrity
  checks, reference identity and fixed-point operations below. Golden vectors
  still require verification on every supported environment and against any
  future Rust implementation.
- The format and its reference identity mechanism must reject unsupported
  versions, invalid or truncated inputs, wrong references, decoded-length
  mismatches and contig-hash mismatches. Checksums cannot guarantee detection
  of every corruption.
- The plan's optimization stopping rule specifies less than 1% improvement,
  but does not define the metric or measurement noise policy. Clarification is
  needed before applying that stopping criterion.

## Format contract

The format is distinct; compatibility with the original tool is not required:

1. Encode each string independently. The public list API retains input order
   and boundaries. Normalize input to lowercase; accept the complete required
   IUPAC alphabet and raise an exception if other symbols are present, except
   gaps (dashes) and only when explicitly set to be filtered.
2. Frame each payload with a codec identifier, format version, mode and
   decoder-relevant parameters, or identify those parameters unambiguously by
   version. Record the expected decoded length and an integrity check. A
   reference-based frame also identifies the normalized reference content;
   the reference itself is stored independently.
3. Compression and decompression use explicitly specified integer operations,
   ranges, rounding, initialization and state transitions. Any lookup tables
   used by the decoder are part of the versioned specification. Golden vectors
   must be decoded in supported environments, including a future Rust
   implementation before claiming interoperability.
4. Reject unsupported modes or versions, invalid framing, missing or wrong
   references, incomplete or malformed payloads, and length or integrity
   mismatches. Integration additionally checks the existing contig hash.
   The caller may supply a maximum decoded length per contig; reject declared
   lengths exceeding a supplied limit before allocating decoded data.
5. Document byte order, field widths and bounds, coder termination, payload
   length, ambiguity representation, reference digest and algorithm-specific
   modelling details before implementing the format. A checksum is not a
   guarantee that every corrupted stream will be detected.

The paper alone does not establish a non-seekable streaming interface or
bounded-memory behaviour. The agreed interface processes lists of complete
sequences; streaming would need separate specification and validation.

### Frame version 1

The following framing identifies the independent implementation, not the
original tool's format. Integers are unsigned and big-endian. The header has
magic `DNAC` (4 bytes), version (1 byte, value 1), mode (1 byte, 0 for
reference-free or 1 for reference-based), decoded length (8 bytes), payload
length (8 bytes), SHA-256 of the normalized decoded sequence (32 bytes), and
SHA-256 of the normalized reference (32 bytes, all zero for reference-free).
The header is followed by the payload and a 32-byte SHA-256 digest of the
header and payload. The payload encoding and its decoder parameters are
specified below.

For a reference-based frame, the first 16 bytes of the reference digest equal
`str_to_uuid(normalized_reference).bytes`, matching the sequence-derived
`RefSeq` ID. The remaining 16 bytes retain the rest of the SHA-256 digest.
Decoding verifies the entire digest, including the reference ID; the reference
is normalized to lowercase first.

The frame checksum detects accidental corruption but is not authentication.
The decoded sequence digest is checked after decoding; reference-based
decoding checks the reference digest before using the payload.

`DnaCompactSeqCodec.get_seq_info` checks framing and checksum and exposes
the declared decoded length, sequence ID and optional reference ID without a
reference. It does not decode or validate the payload or authenticate the
metadata. These values are untrusted until the frame is fully decompressed
against its reference and the resulting sequence and contig hash are verified.

### First-pass matching

The internal first pass represents unmatched runs as literals and exact
matches as a source position, length and orientation. Reference-free matches
use only already decoded symbols in a 4,096-base sliding window, including
reverse-complement matches. Reference-based matches use the independent
reference. Reverse-complement matching excludes `u`, because representing both
`t` and `u` requires a distinction that ordinary complementation loses.
Those bases remain eligible for literal or forward-match encoding.

The minimum match length is 12 bases. Longest matches win; ties are broken by
distance to the current target position, then by lower source position, then
by forward orientation. The window size, threshold and tie-breaking are
independent implementation choices rather than claims about the original
tool. Their serialized representation is specified below.
The reference search scans the full reference. Reduced-workload timings are
recorded above; full-scale performance and any reusable index remain to be
evaluated.

### Binary arithmetic coding

The independent implementation uses an inclusive 32-bit interval initialized
to `[0, 2^32 - 1]`. A bit probability is represented by an integer `p0` in
`[1, 4095]`, with total 4,096. For interval width `w = high - low + 1`,
the zero interval ends at `low + floor(w * p0 / 4096) - 1`; the one interval
begins immediately afterwards. Renormalization uses the standard lower-half,
upper-half and middle-half cases, emitting deferred opposite bits when the
interval leaves the middle half.

At termination, increment the deferred-bit count and emit zero if `low` is
below `2^30`, or one otherwise, followed by the deferred opposite bits.
Complete the last byte with zero bits, then append four zero bytes for decoder
lookahead. Bits within each byte are most significant first. The decoder
starts with the first 32 bits, uses the same interval updates, and requires
the expected number of bits from its enclosing format. The payload decoder
validates the canonical arithmetic encoding; the arithmetic decoder alone
cannot do so. These are explicit choices where the paper does not specify a
bitstream.

### Context model

The independent model predicts each bit in order. It retains the last 128 bits,
initially zero, and uses 11 sequential masks covering the last 1, 2, 4, 6, 8,
10, 11, 12, 13, 14 and 16 bytes. The 11 additional masks from the paper are
`00F0F0F0`, `F0F0F0F0`, `00F8F8F8`, `F8F8F8F8`, `00E0E0E0`,
`E0E0E0E0`, `00F0F0FE`, `AAAAAAAA`, `F00F00FA`, `F000F0FD` and
`F0000F00`. These operate on the least significant 32 history bits. Masked
histories are folded by XORing their 12-bit chunks and selecting the low
12 bits. Each mask owns 4,096 independent slots.

Each slot starts with zero and one counts of one, no last bit or run, and a
zero-probability estimate of 2,048 on a 4,096 scale. Its three predictions
are: `(run+1)*4096/(run+2)` when the last bit was zero (or
`4096/(run+2)` for one, with 2,048 when there is no run), the zero count
times 4,096 divided by the total counts, and the stored estimate. These
non-negative divisions round down; predictions are clamped to 1 through 4,095.
After coding a bit, increment its count; when the total reaches 1,024, replace
both counts with `(count+1)//2`. Update the last-bit run, capped at 255, and
replace the estimate with `(7*estimate + 4096*(bit == 0))//8`.

The 66 predictions become signed features by subtracting 2,048. All 66 weights
start at 64; the bias starts at zero. Let `score` be the bias plus the sum of
weight times feature divided by 4,096. The mixed zero probability is
`2048 + 2048*score/(8192+abs(score))`, clamped to 1 through 4,095. Signed
divisions in the mixer and its updates round toward zero. After coding, let
`error = 4096*(bit == 0) - probability`; add `error/128` to the bias and
`error*feature/(4096*128)` to each corresponding weight. Clamp both bias and
weights to `[-32768, 32768]`, then shift the coded bit into the history.

The run, stationary and nonstationary estimates, hash collisions, initial
weights and adaptation are best guesses because the paper does not fully
specify the lookup tables or training. The rational sigmoid approximates the
paper's logistic mixer using deterministic integer arithmetic; it is not the
original tool's logistic-regression implementation. The model resets for each
payload; record serialization is specified below. No compression or performance
claim follows from these choices.

### Payload version 1

The frame payload begins with an unsigned 64-bit big-endian record count,
followed by the arithmetic-coded record bytes. The arithmetic encoder and
context model both start fresh for each payload. Record bytes and integer
fields are coded most significant bit first. Record fields are:

| Tag | Fields |
|---|---|
| `0` | unsigned 64-bit big-endian positive literal length, then exactly that many literal bytes |
| `1` | unsigned 64-bit big-endian source position and match length, for a forward match |
| `2` | unsigned 64-bit big-endian source position and match length, for a reverse-complement match |

Matches must satisfy the first-pass source and length rules. Reverse matches
are not permitted in reference-based mode. Unknown tags, zero-length
literals, too many records, records exceeding the frame's decoded length,
invalid match bounds, and a final decoded length mismatch are errors. Since
each record contributes at least one byte, the record count cannot exceed the
decoded length. Any caller-supplied decoded-length limit is checked before
payload decoding.

The decoder re-encodes each decoded bit using the same model and requires the
resulting arithmetic stream, including its padding and four lookahead bytes,
to equal the supplied stream. This rejects noncanonical encodings, truncation,
and extra arithmetic bytes; the enclosing frame validates its checksum and
later the reconstructed sequence digest. The public codec must also validate
the normalized IUPAC alphabet. These payload fields are independent format
choices because the paper does not define a complete serialized bitstream.

### Public codec interface

`DnaCompactSeqCodec.encode` accepts a list of strings, an optional reference
string and an opt-in `filter_gaps` flag. It returns one frame per input sequence
in the same order. `decode` accepts the frame list, the optional reference and
an optional `max_decoded_length` limit applied separately to each contig; it
returns the corresponding lowercase strings. The default `None` applies no
limit and may allow excessive resource use for untrusted frames; supply a
finite limit when decoding them. This user decision supersedes the earlier
requirement for a mandatory limit. Empty lists and sequences are valid. A
`None` reference selects reference-free mode; an empty reference is a distinct,
valid reference-based input.

Inputs must be ASCII IUPAC DNA/RNA symbols `acgturyswkmbdhvn`, regardless
of case. Only `-` in target strings may be discarded, and only when
`filter_gaps=True`. References must never contain gaps, even when target gap
filtering is enabled. Both directions normalize reference case identically.
The decoder checks the frame and limit before decoding, rejects non-IUPAC
reconstruction, and compares the reconstructed sequence's SHA-256 digest with
the frame. Seqdb integration must additionally validate the existing contig
hash. The checksum and digest detect corruption but are not authentication.

## Publications

- Roy S, Maity DK, Mukhopadhyay A. A lossless reference-free sequence
  compression algorithm leveraging grammatical, statistical, and substitution
  rules. *Briefings in Functional Genomics* 24, elae050 (2025).
  [doi:10.1093/bfgp/elae050](https://doi.org/10.1093/bfgp/elae050).
- Pratas D, Hosseini M, Pinho AJ. GeCo2: An Optimized Tool for Lossless
  Compression and Analysis of DNA Sequences. *Practical Applications of
  Computational Biology and Bioinformatics*, 13th International Conference.
  [doi:10.1007/978-3-030-23873-5_17](https://doi.org/10.1007/978-3-030-23873-5_17).
- Silva M, Pratas D, Pinho AJ. Efficient DNA sequence compression with neural
  networks. *GigaScience* 9(11), giaa119 (2020).
  [doi:10.1093/gigascience/giaa119](https://doi.org/10.1093/gigascience/giaa119).
- Li P, Wang S, Kim J, Xiong H, Ohno-Machado L, Jiang X. DNA-COMPACT: DNA
  COMpression Based on a Pattern-Aware Contextual Modeling Technique.
  *PLOS ONE* 8(11), e80377 (2013).
  [doi:10.1371/journal.pone.0080377](https://doi.org/10.1371/journal.pone.0080377).
- Alves F, Cogo V, Wandelt S, Leser U, Bessani A. On-Demand Indexing for
  Referential Compression of DNA Sequences. *PLOS ONE* 10(7), e0132460 (2015).
  [doi:10.1371/journal.pone.0132460](https://doi.org/10.1371/journal.pone.0132460).
- Wandelt S, Leser U. FRESCO: Referential Compression of Highly Similar
  Sequences. *IEEE/ACM Transactions on Computational Biology and Bioinformatics*
  10(5), 1275-1288 (2013).
  [doi:10.1109/TCBB.2013.122](https://doi.org/10.1109/TCBB.2013.122).

## Verification

The framing, matching, context model, arithmetic-coding and payload methods
have focused unit tests, including golden frames and hand-calculated coding vectors, model
adaptation, changing probabilities, reference and corruption checks,
first-pass reconstruction, window boundaries, reverse complements and
malformed records. An earlier focused run passed 165 tests with 100% measured
line coverage for the class module, before seqdb integration was implemented.

An earlier isolated curated non-E2E suite reported 8,581 passed, 183 skipped and one
failure: the existing `gen_epix.util`
package lacks a docstring. The repository-wide format check also reported a
missing final newline in `scripts/__init__.py`. Targeted Ruff, Pylint and mypy
checks passed for the current implementation.
Before the optional-limit change, an isolated client-only installation had no
server-extra packages; its import checks passed seven tests with one expected
skip, and the installed codec round-tripped a sequence outside the source
checkout. After the change, an optional-limit round trip also passed with
server-only imports blocked. These checks used Windows and Python 3.14;
cross-environment golden-vector validation remains open.


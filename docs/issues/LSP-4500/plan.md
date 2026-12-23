# LSP-4500 implementation plan

**Status:** Implementation in progress. The user reviews and commits each
increment; reference-free contigs and conversion are implemented.

## Goal and scope

Implement both DNA-COMPACT modes behind `DnaCompactSeqCodec` and integrate
them with seqdb contigs and uploads. Preserve the normalized DNA/RNA IUPAC
sequence, including `u`, and store compressed contigs as base64 text. The
[issue record](../LSP-4500.md) contains the original user-supplied description,
acceptance criterion and later decisions.

The supplied [paper](DNA-COMPACT.pdf) is not a complete bitstream or
implementation specification. The selection does not by itself establish
permission to port the original source or guarantee original-tool compatibility.

## Design and unresolved gates

- **Source and fidelity:** Verify the original source, its third-party
  components, their licensing and the supplementary material before porting.
  Identify missing model, arithmetic-coding and format details. Agree whether
  exact original-tool interoperability is required or a documented,
  DNA-COMPACT-based adaptation with a distinct versioned format is acceptable.
  Do not assume the paper's license grants rights to its source implementation.
- **Determinism:** Specify all decoder-relevant numerical operations, rounding,
  state initialization and update rules. Evaluate deterministic fixed-point or
  other explicitly specified arithmetic; neither Rust nor floating-point flags
  alone establish cross-platform determinism. Any native extension, dependency
  or departure from the Python-port requirement needs approval.
- **Codec interface:** `DnaCompactSeqCodec` exposes class methods for
  lists of sequences, with an optional single reference and explicit gap
  handling. Compression returns a corresponding list of bytes; decompression
  returns strings. Specify and validate an envelope identifying its version,
  mode and all decoding parameters, including reference identity where needed.
- **Reference lifecycle:** `RefSeq` remains independently stored. Resolve
  `ref_seq_code` through existing upload code resolution before reference-based
  decompression, validation and storage. Specify reference preparation and
  reuse without leaking mutable state across sequences or accepting a wrong
  reference.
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
- **Open decisions:** Confirm compatibility target and lawful source use;
  choose the deterministic numerical design and dependencies; specify
  reference mismatch detection and limits for malformed input; and settle the
  exact validation handoff and empty-input behaviour. Resolve material
  decisions before the affected implementation.

## Incremental development steps

1. **Research and specification.** Put the requested cited single-genome
   algorithms comparison in the issue report, including both reference-free
   and reference-based modes, ambiguity support, licensing, speed,
   compression and complexity qualifications.
   
   For DNA-Compact, document the selected modes, source and permissions,
   missing paper details, compatibility target and format contract. Obtain
   approval for unresolved gates.

2. **Codec core.** Add `DnaCompactSeqCodec` under
   `gen_epix/util/seq_codec`, implementing the agreed reference-free and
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
   sets, the nullable `Seq.ref_seq_id` relationship and migration, conversion
   helpers, and compressed-contig validation. Check decoded
   length and the sequence-derived contig hash. Preserve existing formats and
   backend parity across DICT, SA_SQLITE and SA_SQL. Do not compress uncompressed
   contigs during model construction or upload.

   The initial `DNA_COMPACT_B64` format accepts only reference-free, base64-encoded
   frames, fully decodes them during model validation, and supports FASTA
   retrieval.    The conversion command supports this format for gapless reference-free
   sequences.
   Reference-based frames remain disabled until all write paths resolve and
   verify their reference. The future `ref_seq_id` integration must also handle
   legacy pickled DICT sequences without the field and existing SQLite files;
   SQLite `create_all` does not update an existing table.

4. **Upload integration.** Add `ref_seq_code` to `SeqForUpload` and resolve it
   using the existing code-resolution mechanism. Integrate the agreed
   reference-dependent validation handoff; reject missing, inconsistent or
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

6. **Documentation and delivery.** Update affected documentation and the
   issue report after each coherent item. Run the required validation, review
   the final scoped changes, commit coherent items, and create one draft PR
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
- Exercise uploads with compressed and uncompressed contigs, code and ID
  resolution, and rejection paths. Verify existing formats continue to work and
  authorization remains in the existing command policy phases.
- Exercise DICT and isolated SA_SQLITE repositories and perform the SA_SQL
  parity check required for persistence changes. Copy tracked SQLite files
  before tests that write to them.
- Run the repository's required Ruff import, formatting and docstring gates,
  `uv run python run.py test_all --include_e2e=False`, and advisory pylint and
  mypy checks. Run the client-install job steps if client imports or
  dependencies change, the error-code uniqueness check if error codes change,
  and the end-to-end suite if startup, settings or E2E tests change. Report
  every required check as run or not run with its result or reason.
- Completion requires both selected modes used by the seqdb sequence service,
  the requested benchmark report, and all additional requirements in the issue
  record. No quantitative speed or compression threshold has been specified;
  report measurements rather than inventing one.

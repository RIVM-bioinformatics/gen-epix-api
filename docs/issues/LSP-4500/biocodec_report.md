# LSP-4500 biocodec refactor report

## Status: incomplete

This is a partial implementation of [biocodec_plan.md](biocodec_plan.md).
The codecs still write and read their existing formats. Do not enable a
version-2 rollout or consider the plan's codec and integration gates complete.

## Implemented

- Added the 28 concrete `SeqType` alphabets, `AUTO_DETECT`, immutable symbol
  map, codec IDs, reference modes and a frozen `SeqCodecCapability`.
- Added shared argument validation and deterministic alphabet resolution to
  `SeqCodec`. Existing writers have **not** yet been wired to this helper.
- Replaced `SeqInfo` with frozen, optional metadata and compatibility UUID
  properties. Added `get_info()` for the existing codecs: gzip can inspect
  without decompression or compute its canonical content identity on request;
  DNA-COMPACT and JDNA inspect their existing headers.
- `GzipSeqCodec.normalize_frame()` now rewrites streams whose members contain
  a nonzero timestamp or original filename. It retains standard gzip magic and
  sets `MTIME=0`, which means no timestamp rather than a literal year-zero
  date. Legacy read-only decoding remains supported.
- Added canonical metadata checks in SeqDB and golden tests for legacy frames,
  including mixed nucleotide symbols and empty references.

## Remaining work

1. Implement capability declarations on each codec, static public methods,
   `validate()`, `seq_type` on writers and the shared validation integration.
2. Specify and implement typed version-2 gzip, DNA-COMPACT and JDNA readers
   and writers, including strict header/integrity validation, full-symbol
   JDNA records and type-correct complement behavior. Retain version-1 readers
   and explicit legacy writers. Preserve typed gzip extra fields when normalizing.
3. Complete the planned SeqDB conversion/legacy-adapter integration, enforce
   its nucleotide-only policy, and cover new and old frames in integration
   and end-to-end workflows.
4. Complete all verification gates, backend parity checks, and benchmark
   comparisons in the plan before rollout.

## Verification

| Check | Source | Result |
| --- | --- | --- |
| Codec and SeqDB model focused tests | Plan, AGENTS.md | 397 passed, including validation of all 28 explicit alphabets. |
| SeqDB conversion unit tests | Plan | 20 passed with the existing project Conda Python. |
| Ruff imports, format and docstrings | CI, AGENTS.md | Passed repository-wide. |
| Docstring structural audit | `write-docstring-py` skill | Passed with non-blocking package re-export warnings. |
| Pylint changed files | AGENTS.md | Advisory findings in existing files and many-attribute data classes. After extracting validation helpers, the shared-contract check reports only the two data-class attribute-count findings; exit 8. |
| Mypy changed files | AGENTS.md | Advisory run reported 406 errors in 111 files, including one existing unreachable statement in SeqDB; no errors were reported under `gen_epix/biocodec`. |
| Curated non-E2E suite | CI, AGENTS.md | Started in the existing project Conda environment and interrupted during SeqDB integration; no final suite result. `uv run --no-sync` could not start it because `fire` is absent from `.venv`. |
| Client-only install and imports | CI, AGENTS.md | Import isolation: 8 passed in the existing Conda environment. The incomplete `.venv` failed one environment-assumption test; a fresh base-only installation was not run. |
| DICT and SA_SQLITE integration | Plan, AGENTS.md | Four existing gapped-gzip upload cases passed in the interrupted suite, with and without endpoints on both backends. New typed-codec integration is not implemented. |
| SA_SQL parity | Plan, AGENTS.md | Not run: Docker daemon is unavailable. |
| E2E and benchmark | Plan | Not run; typed codecs and integration are incomplete. |
| New error-code uniqueness | AGENTS.md | Not applicable: no new or changed error codes. |
| Release publication and Graphify update | CI workflows | Not applicable: neither a release nor graph regeneration was requested. Graphify query failed because its existing graph JSON is malformed. |
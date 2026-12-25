# LSP-4500 biocodec refactor report

## Status: incomplete

This is a partial implementation of [biocodec_plan.md](biocodec_plan.md).
The codecs still write and read their existing formats. Do not enable a
version-2 rollout or consider the plan's codec and integration gates complete.

## Implemented

- Added the 28 concrete `Alphabet` alphabets, `AUTO_DETECT`, immutable symbol
  map, codec IDs, `RefSeqMode` and a frozen `SeqCodecCapability`, in
  `seq_coded_capability.py`. Existing codec capability declarations describe
  legacy functionality, not the planned typed format.
- Gzip supports all 28 alphabets, including gap and stop symbols, while SeqDB
  still validates ungapped IUPAC DNA. Gzip decoding now retains gaps; SeqDB's
  normalization removes them. This intentionally changes decoding of legacy
  gzip frames containing gaps.
- Standardized codec IDs as class constants while retaining the `DNAC` and
  `JDNA` version-1 wire signatures. Renamed JDNA's normalized sequence bytes
  to `ascii_seq` and `ascii_ref_seq`.
- Corrected the `SeqInfo` rename: `seq_hash` is the 16-byte digest, while
  `seq_id` exposes its UUID representation. Updated the SeqDB caller and tests.
- Added single-item `encode()` and `decode()`, iterable `encode_many()` and
  `decode_many()`, lazy per-sequence `encode_stream()` and `decode_stream()`,
  `validate()`, `get_capabilities()` and `get_dependencies()`. SeqDB and
  existing tests now use the appropriate single or batch operations. Stream
  errors occur during iteration and earlier results remain delivered.
  Separate `*_many_iter()` aliases would duplicate the streaming methods and
  were not added. The JDNA stream rebuilds its reference index per item;
  batch encoding can reuse it. Structural-only gzip validation checks its
  header, not payload or trailer integrity; full validation decodes it.
- Added single, batch and lazy-stream transcoding using decode then encode,
  with distinct source and target references. Added full-frame `decode_region`
  and cheap, approximate encoded-size estimates. `build_index()` raises the
  public `UnsupportedOperationError` because these codecs do not offer
  indexed access.
- Added shared argument validation and deterministic alphabet resolution to
  `SeqCodec`. Existing writers have **not** yet been wired to this helper.
- Replaced `SeqInfo` with frozen, optional metadata and compatibility UUID
  properties. Added `get_info()` for the existing codecs: gzip can inspect
  without decompression or compute its canonical content identity on request;
  DNA-COMPACT and JDNA inspect their existing headers.
- `GzipSeqCodec.normalize_frame()` now rewrites streams whose members contain
  a nonzero timestamp or original filename. It retains standard gzip magic and
  sets `MTIME=0`, which means no timestamp rather than a literal year-zero
  date. The actual emitted gzip signature is two bytes, `1f 8b`
  (`CodecId.GZIP = 0x1f8b`). Legacy read-only decoding remains supported.
- Added canonical metadata checks in SeqDB and golden tests for legacy frames,
  including mixed nucleotide symbols and empty references.
- SeqDB now rejects non-IUPAC-DNA symbols, including `u`, while filtering
  gaps. Reference-based targets and references are checked after decoding;
  direct CRUD and sample upload validate them before persistence. Shared
  legacy codecs continue to support their broader nucleotide alphabet.
- The older dated [implementation plan](plan.md) predates the DNA-only SeqDB
  policy and the singular/batch API split; this plan supersedes those details.

## Remaining work

1. Convert the inherited classmethod-based public interface to the planned
   static-method contract, add `alphabet` on writers and integrate shared
   capability validation. The current methods are callable on classes but
   are not all static methods, and concrete codecs are still instantiable.
   The DNA-COMPACT and JDNA legacy capabilities cover six ungapped nucleotide
   alphabets; standard gzip has no sequence-format version.
2. Specify and implement typed version-2 gzip, DNA-COMPACT and JDNA readers
   and writers, including strict header/integrity validation, full-symbol
   JDNA records and type-correct complement behavior. Retain version-1 readers
   and explicit legacy writers. Preserve typed gzip extra fields when normalizing.
3. Complete the planned SeqDB conversion/legacy-adapter integration and
   cover new and old frames in integration and end-to-end workflows.
4. Complete all verification gates, backend parity checks, and benchmark
   comparisons in the plan before rollout.

## Verification

Latest rename and gzip follow-up, using the existing Conda environment:

| Check | Result |
| --- | --- |
| Codec and SeqDB model tests after the final signature rename | 461 passed. |
| SeqDB service and upload integration tests | 474 passed, 6 skipped. |
| Curated non-E2E suite | 8887 passed, 183 skipped; run before the final `decode(encoded_seq=...)` signature rename, which the focused tests subsequently verified. |
| Repository-wide Ruff imports, format and docstrings | Passed after the final edits. |
| SeqInfo docstring audit | Passed. |
| Pylint | Base and gzip passed; the wider changed-file run reports complexity, inference and duplication findings. |
| Mypy | 276 advisory errors in 97 files; the changed codec files had no reported errors, and SeqDB's existing unreachable statement remains. |
| Client import isolation | 8 passed in Conda; a clean client-only installation was not run. |
| SQL Server parity | Not run: the Docker daemon is unavailable. |

Earlier implementation verification:

| Check | Source | Result |
| --- | --- | --- |
| Codec, SeqDB model, conversion, upload verification and repository unit tests | Plan, AGENTS.md | 585 passed with the existing project Conda Python. |
| Ruff imports, format and docstrings | CI, AGENTS.md | Passed repository-wide. |
| Docstring structural audit | `write-docstring-py` skill | Passed with non-blocking package re-export warnings. |
| Pylint changed files | AGENTS.md | The shared codec interface and gzip module pass; the wider changed-file run reports existing complexity, module length and duplication warnings. |
| Mypy changed files | AGENTS.md | Advisory run in Conda reported 276 errors in 97 files, including an existing unreachable statement in SeqDB; none were reported in the changed codec files or service. |
| Curated non-E2E suite | CI, AGENTS.md | Conda: 8857 passed, 183 skipped. The configured uv environment lacked `fire`. |
| Client-only install and imports | CI, AGENTS.md | Import isolation: 8 passed in the existing Conda environment. The incomplete `.venv` failed one environment-assumption test; a fresh base-only installation was not run. |
| DICT and SA_SQLITE integration | Plan, AGENTS.md | 20 gzip, DNA-COMPACT, JDNA and rejected-RNA upload/conversion cases passed, with and without endpoints on both backends. New typed-codec integration is not implemented. |
| SA_SQL parity | Plan, AGENTS.md | Not run: Docker daemon is unavailable. |
| E2E and benchmark | Plan | Not run; typed codecs and integration are incomplete. |
| New error-code uniqueness | AGENTS.md | Not applicable: no new or changed error codes. |
| Release publication and Graphify update | CI workflows | Not applicable: neither a release nor graph regeneration was requested. Graphify query failed because its existing graph JSON is malformed. |
| Documentation references | `update-docs` skill | The repository-wide check reports six unrelated existing link/line-range errors; no related pages were modified to fix those pre-existing issues. |
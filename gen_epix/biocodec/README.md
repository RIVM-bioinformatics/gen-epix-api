# biocodec

Encode, decode and inspect biological data from Python or the command line.
`biocodec` groups codecs by the type of data they handle.

**Sequence codecs are currently the only implemented type.** They share the
[`SeqCodec`](./seq/base.py) Python interface and the `seq` CLI command group.
Use them with individual DNA, RNA or protein sequences, or process a FASTA
file.

[Installation](#installation) · [Codec types](#codec-types) ·
[Quick start](#sequence-quick-start) ·
[Choosing a sequence codec](#choosing-a-sequence-codec) ·
[CLI recipes](#sequence-cli-recipes) · [Python API](#sequence-python-api) ·
[Encoded FASTA](#encoded-fasta-format) ·
[Sequence hashes](#sequence-and-reference-hashes) ·
[Troubleshooting](#troubleshooting)

## Installation

Requires Python 3.14 or newer. The command-line interface uses Python's
standard library and needs no external services.

From the repository root, install into an activated virtual environment:

```sh
python -m pip install .
biocodec --help
```

If you use `uv` from a source checkout, run `uv run biocodec --help`.

## Codec types

A **codec type** determines what data you can work with and which commands
and file formats apply. A **codec** determines how to represent that data.
For example, in `biocodec seq encode --codec gzip input.fa`, `seq` selects
sequence data and `gzip` selects the encoder.

```sh
biocodec types         # List implemented types (currently: seq)
biocodec seq --help    # Show operations for sequences
biocodec seq codecs    # List available sequence codecs and their requirements
```

The general command form is `biocodec <type> <command> [options]`. A future
type for allele profiles, for example, would define its own Python interface
and file formats.

## Sequence quick start

**Start with `adaptive`** if you don't need a particular binary format. It
chooses the smallest available encoding for each contig. Different contigs can
use different codecs, and the decoder identifies each one automatically.

### Command line

Save the following as `input.fa`:

```fasta
>first
ACGT
ACGT
>second
TTNN
```

Encode the file, inspect the encoded sequences, then decode them:

```sh
biocodec seq encode --codec adaptive -o encoded.fa input.fa
biocodec seq inspect encoded.fa
biocodec seq decode -o decoded.fa encoded.fa
```

Inspection prints one JSON object per contig. `header` contains the original
description and `info.codec_id` identifies the codec used for that contig.
The decoded file contains:

```fasta
>first
acgtacgt
>second
ttnn
```

Headers and record order survive the round trip. Sequence case and line
wrapping do not. If uppercase and lowercase carry different meanings in your
data, such as soft masking, keep the original file.

### Python

No files are needed for a single sequence. Pass a string to `encode` and
keep the returned `bytes` as the **encoded sequence**.

```python
from biocodec import AdaptiveSeqCodec

encoded_seq = AdaptiveSeqCodec.encode("ACGTACGT")
assert AdaptiveSeqCodec.decode(encoded_seq) == "acgtacgt"

info = AdaptiveSeqCodec.get_info(encoded_seq)
print(info.codec_id.name, len(encoded_seq))
```

## Choosing a sequence codec

| CLI name | Python class | Reference | When to use it |
| --- | --- | --- | --- |
| `adaptive` | `AdaptiveSeqCodec` | Optional | Choose per sequence without committing to one format. |
| `ascii` | `AsciiSeqCodec` | Forbidden | Store canonical sequence text without compression. |
| `gzip` | `GzipSeqCodec` | Forbidden | Compress sequence text with gzip, including protein sequences. |
| `jdna` | `JdnaSeqCodec` | Required | Encode ungapped nucleotide sequences against a known reference. |

Adaptive encoding compares ASCII and gzip, and considers JDNA when a
compatible reference is supplied. The adaptive encoder returns the chosen
codec's output directly, without adding a wrapper.

Use the installed version's registry to see supported alphabets, gap
filtering and reference requirements:

```sh
biocodec seq codecs
biocodec seq encode --help
```

Only `seq encode` requires `--codec`. Both `seq decode` and `seq inspect`
identify the codec from each encoded sequence.

## Sequence CLI recipes

### Encode against a reference

Save this single record as `ref.fa` and use `input.fa` from the quick start:

```fasta
>reference
ACGTACGT
```

```sh
biocodec seq encode --codec jdna --reference ref.fa -o relative.fa input.fa
biocodec seq decode --reference ref.fa -o restored.fa relative.fa
```

The same reference is shared across all target contigs, not matched by
header. Keep it available for decoding. This also applies when `adaptive`
uses the reference to compress only some records.

### Stream through a pipeline

Input paths accept plain or gzip-compressed FASTA, detected by content.
Use `-` for plain FASTA on stdin. Without `-o`, output goes to stdout.

```sh
biocodec seq encode --codec gzip input.fa | biocodec seq decode -
```

`--codec gzip` compresses **each sequence**, not the whole FASTA file.
The CLI writes plain text even if the output filename ends in `.gz`.

### Change the payload representation

The default is Base64. To use hexadecimal, specify it consistently:

```sh
biocodec seq encode --codec ascii --payload-encoding hex -o hex.fa input.fa
biocodec seq inspect --payload-encoding hex hex.fa
biocodec seq decode --payload-encoding hex -o from-hex.fa hex.fa
```

`--encoding` is a separate option for the FASTA file's character encoding.
It defaults to ASCII. Use `--encoding utf-8` on each command for UTF-8 headers.

### Inspect or limit decoding

```sh
biocodec seq inspect --decode encoded.fa
biocodec seq decode --max-decoded-length 1000000 -o bounded.fa encoded.fa
```

`inspect --decode` asks the codec to fill in missing metadata where possible.
Unknown fields remain `null`. Metadata alone does not verify the contents.
The decoding limit applies to **each contig**, not the sum of all records.

## Sequence Python API

Use `SeqCodec` for shared operations such as reading FASTA. To encode or
decode data, call class methods on a concrete subclass such as
`AdaptiveSeqCodec` or `GzipSeqCodec`. Import these classes from
[`biocodec`](./__init__.py).

### Read FASTA without encoding

```python
from biocodec import SeqCodec

for header, sequence in SeqCodec.read_fasta_records("input.fa"):
    print(header, len(sequence))

assert list(SeqCodec.read_fasta("input.fa")) == ["ACGTACGT", "TTNN"]
assert SeqCodec.read_reference_fasta("ref.fa") == "ACGTACGT"
```

The readers join sequence lines without lowercasing or checking the alphabet.
`read_fasta` discards headers. `read_reference_fasta` raises `ValueError`
unless there is exactly one contig. Inputs can be paths, open text streams or
gzip-compressed binary streams. Caller-provided streams remain open.

### Encode and decode in memory

```python
from io import StringIO

from biocodec import AdaptiveSeqCodec

source = StringIO(">alpha\nAC-GT\n>beta\nTTNN\n")
encoded = StringIO()
AdaptiveSeqCodec.encode_fasta(source, encoded, filter_gaps=True)

encoded.seek(0)
decoded = StringIO()
AdaptiveSeqCodec.decode_fasta(encoded, decoded, max_decoded_length=4)
assert decoded.getvalue() == ">alpha\nacgt\n>beta\nttnn\n"
```

`filter_gaps=True` (CLI: `--filter-gaps`) permanently removes target gaps.
Omit it to retain gaps with a codec that supports the gapped alphabet.
The FASTA methods also accept paths instead of streams. They retain the
current record and any shared reference rather than the entire input file.

### Use a reference sequence directly

```python
from biocodec import AdaptiveSeqCodec, JdnaSeqCodec

reference = "acgtacgt"
encoded_seq = JdnaSeqCodec.encode("acgtacga", ref_seq=reference)
assert AdaptiveSeqCodec.decode(encoded_seq, ref_seq=reference) == "acgtacga"
```

Pass **sequence text** as `ref_seq` for individual sequences. For `encode_fasta`
and `decode_fasta`, pass a **FASTA path or stream** as `reference` instead.

### Batch, stream or convert sequences

```python
from biocodec import AdaptiveSeqCodec, GzipSeqCodec

sequences = ["acgt", "ttnn"]
encoded_seqs = AdaptiveSeqCodec.encode_many(sequences)
assert AdaptiveSeqCodec.decode_many(encoded_seqs) == sequences

stream = AdaptiveSeqCodec.encode_stream(iter(sequences))
for sequence in AdaptiveSeqCodec.decode_stream(stream):
    print(sequence)

converted = AdaptiveSeqCodec.transcode(encoded_seqs[0], GzipSeqCodec)
assert GzipSeqCodec.decode(converted) == "acgt"
```

Batch methods return lists in input order. Stream methods yield one item
at a time and can raise after earlier items have been consumed.

## Encoded FASTA format

An encoded file uses FASTA **record boundaries**, but its payloads are
**not biological sequences**. Each record contains the original `>` header
followed by one encoded sequence represented as Base64 or hex. Decode it before
using tools that expect nucleotide or protein symbols.

- Each encoded sequence includes a codec signature. The payload representation is
  not stored in the header or detected automatically.
- Text encoding adds overhead. A smaller binary representation does not guarantee a
  smaller FASTA file. Use the binary Python API if you don't need text records.
- Both LF and CRLF input and wrapped records are supported. Output uses one
  sequence or payload line per record. Duplicate headers are preserved.

## Sequence and reference hashes

`seq_hash` identifies the sequence content, not its compressed representation.
`ref_seq_hash` identifies the reference used to encode it, if any. Both use
the first 16 bytes of the SHA-256 digest of the lowercase ASCII sequence.
FASTA headers and line breaks are excluded, so changing a header, wrapping
or letter case does not change the hash.

`SeqCodec.get_seq_hash()` retains gaps. If you encoded with `filter_gaps=True`,
remove `-` from the target before computing its hash for comparison.

| Codec | How the hashes are stored or obtained |
| --- | --- |
| `ascii` | Computes `seq_hash` from the stored sequence during inspection. |
| `gzip` | Does not store `seq_hash`. Use `get_info(encoded_seq, decode=True)` or `biocodec seq inspect --decode` to compute it. |
| `jdna` | Stores both full 32-byte SHA-256 digests in the binary header, not the FASTA header. Inspection exposes the first 16 bytes of each. Decoding checks the full digests against the supplied reference and reconstructed sequence. |
| `adaptive` | Uses the selected codec's behavior. Supplying a reference does not mean every contig uses it. |

Python returns hashes as `bytes` and the CLI prints them as 32 lowercase
hexadecimal characters. An unavailable hash is `None` in Python and `null`
in JSON. To check which reference an encoded sequence expects:

```python
from biocodec import JdnaSeqCodec, SeqCodec

reference = "ACGTACGT"
encoded_seq = JdnaSeqCodec.encode("ACGTACGA", ref_seq=reference)
info = JdnaSeqCodec.get_info(encoded_seq)

assert info.ref_seq_hash == SeqCodec.get_seq_hash(reference)
assert info.seq_hash == SeqCodec.get_seq_hash("acgtacga")
```

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `biocodec` is not found | Activate the virtual environment where you installed the package and check that its scripts directory is on `PATH`. |
| Invalid payload or unknown codec signature | Check that the input is encoded FASTA and that `--payload-encoding` matches the encoder. |
| Reference error | Supply the original single-contig reference. Input and reference cannot both use stdin. |
| Unsupported symbols | Check `biocodec seq codecs`. Only remove gaps if they are not meaningful. |
| Character decoding error | Set `--encoding` to the actual character encoding of the FASTA files. |

Exit status is `0` for success, `1` for data or I/O errors and `2` for
invalid command syntax. Diagnostics go to stderr. **Check the exit status
before using output**: records written before an error may still be present.
Use an output path distinct from the input and reference.

## Development

To work on the package, install it in editable mode from the repository root:

```sh
python -m pip install -e .
biocodec seq codecs
```

See the [sequence interface](./seq/base.py), [codec specifications](./seq/seq_codec_spec.py)
and [encoded sequence metadata](./seq/seq_info.py) for the Python contracts.

## License

European Union Public Licence 1.2 (EUPL-1.2).

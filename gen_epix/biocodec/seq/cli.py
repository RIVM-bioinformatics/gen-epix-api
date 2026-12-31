"""Adapt sequence CLI options and standard streams to the FASTA codec API."""

import argparse
import codecs
import json
import sys
from contextlib import ExitStack, closing
from dataclasses import asdict
from enum import Enum
from io import TextIOWrapper
from typing import TextIO

from gen_epix.biocodec.seq import (
    AdaptiveSeqCodec,
    AsciiSeqCodec,
    DnaCompactSeqCodec,
    GzipSeqCodec,
    JdnaSeqCodec,
    SeqCodec,
)
from gen_epix.biocodec.seq.base import PAYLOAD_ENCODINGS, FastaSource


class SeqCodecCLI:
    """Encapsulates the sequence codec registry, FASTA commands and inspection."""

    DESCRIPTION = "Work with sequence frames in FASTA records"
    CODECS: dict[str, type[SeqCodec]] = {
        codec.CODEC_ID.name.lower().replace("_", "-"): codec
        for codec in (
            AdaptiveSeqCodec,
            AsciiSeqCodec,
            DnaCompactSeqCodec,
            GzipSeqCodec,
            JdnaSeqCodec,
        )
    }

    @classmethod
    def _json_value(cls, value: object) -> object:
        """Convert metadata before JSON handles integer enums as numbers."""
        if isinstance(value, Enum):
            return value.name
        if isinstance(value, bytes):
            return value.hex()
        if isinstance(value, tuple):
            return [cls._json_value(item) for item in value]
        return value

    @staticmethod
    def _standard_stream(stack: ExitStack, stream: TextIO, encoding: str) -> TextIO:
        """Apply the FASTA encoding without taking ownership of the process stream."""
        if not hasattr(stream, "buffer"):
            return stream
        wrapper = TextIOWrapper(stream.buffer, encoding=encoding, newline="")
        stack.callback(wrapper.detach)
        return wrapper

    @classmethod
    def configure(cls, parser: argparse.ArgumentParser) -> None:
        """Register sequence operations and their command-specific arguments."""
        commands = parser.add_subparsers(dest="operation", required=True)
        listing = commands.add_parser("codecs", help="List encoders and their specs")
        listing.set_defaults(handler=cls.list_codecs)
        encode = commands.add_parser("encode", help="Encode FASTA contigs")
        decode = commands.add_parser("decode", help="Decode FASTA frames")
        inspect = commands.add_parser(
            "inspect", help="Print frame metadata as JSON Lines"
        )

        # All three commands consume the same FASTA record structure.
        for command in (encode, decode, inspect):
            command.add_argument(
                "source", help="Plain or gzip FASTA path, or - for stdin"
            )
            command.add_argument(
                "--encoding",
                default="ascii",
                help="FASTA text encoding (default: ascii)",
            )
            command.add_argument(
                "--payload-encoding", choices=PAYLOAD_ENCODINGS, default="base64"
            )
            command.set_defaults(handler=cls.run)
        for command in (encode, decode):
            command.add_argument("--reference", help="Single-contig FASTA path or -")
            command.add_argument(
                "-o", "--output", default="-", help="Output path (default: stdout)"
            )

        encode.add_argument("--codec", required=True, choices=cls.CODECS)
        encode.add_argument(
            "--filter-gaps", action="store_true", help="Remove target gaps"
        )
        decode.add_argument("--max-decoded-length", type=int, help="Limit per contig")
        inspect.add_argument(
            "--decode",
            action="store_true",
            help="Decode for missing metadata where supported",
        )

    @classmethod
    def list_codecs(cls, _args: argparse.Namespace) -> None:
        """Print the reference, gap filtering and alphabet policy for each codec."""
        for name, codec in cls.CODECS.items():
            spec = codec.SPEC
            alphabets = ",".join(sorted(x.name for x in spec.supported_alphabets))
            print(
                f"{name}\treference={spec.ref_seq_mode.name}\tfilter_gaps={spec.supports_filter_gaps}\talphabets={alphabets}"
            )

    @classmethod
    def run(cls, args: argparse.Namespace) -> None:
        """Route FASTA paths and borrowed streams to the selected operation.

        Raises:
            ValueError: If both inputs use stdin or a record is invalid.
        """
        try:
            codecs.lookup(args.encoding)
        except LookupError as error:
            raise ValueError(str(error)) from error
        reference = getattr(args, "reference", None)
        if args.source == reference == "-":
            raise ValueError("Input and reference cannot both use stdin")
        with ExitStack() as stack:
            source = args.source
            if source == "-":
                source = cls._standard_stream(stack, sys.stdin, args.encoding)
            if reference == "-":
                reference = cls._standard_stream(stack, sys.stdin, args.encoding)
            if args.operation == "inspect":
                cls.inspect(source, args)
                return

            output = args.output
            if output == "-":
                output = cls._standard_stream(stack, sys.stdout, args.encoding)
            if args.operation == "encode":
                cls.CODECS[args.codec].encode_fasta(
                    source,
                    output,
                    reference=reference,
                    filter_gaps=args.filter_gaps,
                    encoding=args.encoding,
                    payload_encoding=args.payload_encoding,
                )
            else:
                AdaptiveSeqCodec.decode_fasta(
                    source,
                    output,
                    reference=reference,
                    max_decoded_length=args.max_decoded_length,
                    encoding=args.encoding,
                    payload_encoding=args.payload_encoding,
                )

    @classmethod
    def inspect(cls, source: FastaSource, args: argparse.Namespace) -> None:
        """Print one JSON object per record without assuming metadata is verified.

        Raises:
            ValueError: If a payload or frame cannot be inspected.
        """
        with closing(SeqCodec.read_fasta_records(source, args.encoding)) as records:
            for number, (header, payload) in enumerate(records, 1):
                try:
                    info = AdaptiveSeqCodec.get_fasta_record_info(
                        payload, args.payload_encoding, decode=args.decode
                    )
                except ValueError as error:
                    raise ValueError(f"Record {number}: {error}") from error
                fields = {
                    key: cls._json_value(value) for key, value in asdict(info).items()
                }
                print(json.dumps({"header": header, "info": fields}))

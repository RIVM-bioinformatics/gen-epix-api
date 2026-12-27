"""Expose the biocodec entry point and route commands to registered data types."""

import argparse
import sys
from collections.abc import Sequence
from typing import ClassVar
from zlib import error as ZlibError

from gen_epix.biocodec.seq.cli import SeqCodecCLI


class BiocodecCLI:
    """Encapsulates type discovery and command dispatch for both entry points."""

    GROUPS: ClassVar[dict[str, type[SeqCodecCLI]]] = {"seq": SeqCodecCLI}

    @classmethod
    def build_parser(cls) -> argparse.ArgumentParser:
        """Build a parser with one command group per registered data type."""
        parser = argparse.ArgumentParser(prog="biocodec")
        groups = parser.add_subparsers(required=True)
        listing = groups.add_parser("types", help="List codec types")
        listing.set_defaults(handler=cls.list_types)
        for name, group in cls.GROUPS.items():
            group.configure(groups.add_parser(name, help=group.DESCRIPTION))
        return parser

    @classmethod
    def list_types(cls, _args: argparse.Namespace) -> None:
        """Print the registered type names, one per line."""
        print(*cls.GROUPS, sep="\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Run a command, reserving stdout for its result.

    Args:
        argv: Arguments without the executable name, or None for process arguments.

    Returns:
        Zero for success or one for an input or output error.

    Raises:
        SystemExit: For help (zero) or invalid command syntax (two).
    """
    args = BiocodecCLI.build_parser().parse_args(argv)
    try:
        args.handler(args)
    except (OSError, ValueError, EOFError, ZlibError) as error:
        print(f"biocodec: {error}", file=sys.stderr)
        return 1
    return 0

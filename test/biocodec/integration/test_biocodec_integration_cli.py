"""Exercise the module entry point across process and file boundaries."""

import base64
import gzip
import json
import subprocess
import sys
from pathlib import Path

import pytest

from gen_epix.biocodec import AdaptiveSeqCodec

pytestmark = pytest.mark.integration


def _run(*args: str, data: bytes = b"", status: int = 0) -> bytes:
    """Run the CLI and verify the expected exit status."""
    result = subprocess.run(
        [sys.executable, "-m", "gen_epix.biocodec", *args],
        input=data,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == status, result.stderr
    if status:
        assert result.stderr
    else:
        assert not result.stderr
    return result.stdout


def test_discovery() -> None:
    """Expose only registered command paths."""
    assert _run("types").splitlines() == [b"seq"]
    assert b"seq" in _run("--help")
    assert b"--payload-encoding" in _run("seq", "encode", "--help")
    assert b"adaptive" in _run("seq", "codecs")
    assert not _run("encode", status=2)


@pytest.mark.parametrize("payload", ["base64", "hex"])
def test_round_trip(tmp_path: Path, payload: str) -> None:
    """Round-trip wrapped gzip FASTA with duplicate UTF-8 headers through pipes."""
    path = tmp_path / "input"
    header = "id \u00e9"
    path.write_bytes(
        gzip.compress(f">{header}\r\nAC-\r\nGT\r\n>{header}\r\nTT\r\n".encode())
    )
    options = ["--encoding", "utf-8", "--payload-encoding", payload]
    encoded = _run(
        "seq", "encode", "--codec", "adaptive", "--filter-gaps", *options, str(path)
    )
    unpack = bytes.fromhex if payload == "hex" else base64.b64decode
    frames = [unpack(line) for line in encoded.decode().splitlines()[1::2]]
    assert [AdaptiveSeqCodec.decode(frame) for frame in frames] == ["acgt", "tt"]
    rows = [
        json.loads(line)
        for line in _run("seq", "inspect", *options, "-", data=encoded).splitlines()
    ]
    assert [row["header"] for row in rows] == [header, header]
    assert [row["info"]["encoded_size"] for row in rows] == list(map(len, frames))
    assert (
        _run("seq", "decode", *options, "-", data=encoded)
        == f">{header}\nacgt\n>{header}\ntt\n".encode()
    )


def test_partial_failure() -> None:
    """Retain the preceding record and report the failing record on stderr."""
    encoded = _run("seq", "encode", "--codec", "ascii", "-", data=b">first\nacgt\n")
    result = subprocess.run(
        [sys.executable, "-m", "gen_epix.biocodec", "seq", "decode", "-"],
        input=encoded + b">second\n!\n",
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 1
    assert result.stdout == b">first\nacgt\n"
    assert b"Record 2" in result.stderr
    assert not _run(
        "seq", "decode", "--max-decoded-length", "3", "-", data=encoded, status=1
    )


def test_reference_and_aliases(tmp_path: Path) -> None:
    """Reject conflicting paths and malformed references without truncation."""
    path = tmp_path / "input.fa"
    targets = b">a\nacgtacgt\n>b\nacgtacga\n"
    path.write_bytes(targets)
    reference = b">ref\nacgtacgt\n"
    args = ["seq", "encode", "--codec", "jdna", "--reference", "-", str(path)]
    assert not _run(*args, "-o", str(path), data=reference, status=1)
    assert path.read_bytes() == targets
    assert not _run(*args, data=targets, status=1)
    assert not _run(*args, data=b"acgt", status=1)
    encoded = tmp_path / "encoded.fa"
    _run(*args, "-o", str(encoded), data=reference)
    assert not _run("seq", "decode", str(encoded), status=1)
    assert (
        _run("seq", "decode", "--reference", "-", str(encoded), data=reference)
        == targets
    )

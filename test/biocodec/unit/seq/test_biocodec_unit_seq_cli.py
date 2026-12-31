"""Exercise sequence command handlers with borrowed text streams."""

import json
import sys
from io import StringIO

import pytest

from gen_epix.biocodec import AsciiSeqCodec, GzipSeqCodec
from gen_epix.biocodec.cli import main


def test_codec_specs(capsys: pytest.CaptureFixture[str]) -> None:
    """List usable names and codec policies."""
    assert main(["seq", "codecs"]) == 0
    listing = capsys.readouterr().out
    assert "jdna\treference=REQUIRED" in listing
    assert "dna-compact\treference=OPTIONAL" in listing
    assert "filter_gaps=True" in listing
    assert "DNA_ACGT" in listing


def test_inspect_mixed_codecs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report native frame IDs, not the adaptive dispatcher ID."""
    frames = [AsciiSeqCodec.encode("acgt"), GzipSeqCodec.encode("tt")]
    source = StringIO(
        "".join(f">id {i}\n{frame.hex()}\n" for i, frame in enumerate(frames))
    )
    output = StringIO()
    monkeypatch.setattr(sys, "stdin", source)
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["seq", "inspect", "--decode", "--payload-encoding", "hex", "-"]) == 0
    rows = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [row["header"] for row in rows] == ["id 0", "id 1"]
    assert [row["info"]["codec_id"] for row in rows] == ["ASCII", "GZIP"]
    assert [row["info"]["decoded_size"] for row in rows] == [4, 2]
    assert not source.closed
    source.seek(0)
    output.seek(0)
    output.truncate()
    assert main(["seq", "decode", "--payload-encoding", "hex", "-"]) == 0
    assert output.getvalue() == ">id 0\nacgt\n>id 1\ntt\n"


@pytest.mark.parametrize(
    "arguments",
    [
        ["encode", "--codec", "jdna", "-"],
        ["encode", "--codec", "jdna", "--reference", "-", "-"],
        ["decode", "--encoding", "unknown-encoding", "-"],
        ["inspect", "-"],
    ],
)
def test_input_errors(
    arguments: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep input errors off stdout."""
    monkeypatch.setattr(sys, "stdin", StringIO(">one\nacgt\n"))
    assert main(["seq", *arguments]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("biocodec:")
    assert not captured.out

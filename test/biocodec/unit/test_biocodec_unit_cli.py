"""Check command routing and separation of results from diagnostics."""

import argparse

import pytest

from gen_epix.biocodec.cli import main


def test_list_types(capsys: pytest.CaptureFixture[str]) -> None:
    """List only the registered sequence group."""
    assert main(["types"]) == 0
    assert capsys.readouterr().out == "seq\n"


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["encode"],
        ["other"],
        ["seq"],
        ["seq", "other"],
        ["seq", "encode", "--codec", "other", "-"],
    ],
)
def test_usage_errors(args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Reject missing or unknown groups, operations and codecs."""
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "usage:" in captured.err


def test_unexpected_errors_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not disguise a handler defect as a usage or input error."""

    def fail(_args: argparse.Namespace) -> None:
        raise KeyError("unexpected")

    monkeypatch.setattr(
        "gen_epix.biocodec.cli.BiocodecCLI.list_types", staticmethod(fail)
    )
    with pytest.raises(KeyError, match="unexpected"):
        main(["types"])

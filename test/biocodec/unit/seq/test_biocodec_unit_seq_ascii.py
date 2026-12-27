"""Test ASCII sequence encoding, validation and metadata."""

import pytest

from gen_epix.biocodec import ALPHABET_SYMBOLS_MAP, Alphabet, AsciiSeqCodec, SeqCodecId


@pytest.mark.parametrize("alphabet", ALPHABET_SYMBOLS_MAP)
def test_ascii_round_trips_every_alphabet(alphabet: Alphabet) -> None:
    """Test ascii round trips every alphabet."""
    seq = "".join(sorted(ALPHABET_SYMBOLS_MAP[alphabet]))
    frame = AsciiSeqCodec.encode(seq.upper(), alphabet=alphabet)
    assert frame[:4] == SeqCodecId.ASCII.value.to_bytes(4, "big")
    assert AsciiSeqCodec.decode(frame) == seq
    assert AsciiSeqCodec.get_info(frame).alphabet == alphabet
    assert AsciiSeqCodec.estimate_encoded_size(seq) == len(frame)


def test_ascii_validation_and_metadata() -> None:
    """Test ascii validation and metadata."""
    frame = AsciiSeqCodec.encode("A-C", filter_gaps=True, alphabet=Alphabet.DNA_ACGT)
    assert AsciiSeqCodec.decode(frame) == "ac"
    assert AsciiSeqCodec.get_info(frame).seq_hash == AsciiSeqCodec.get_seq_hash("AC")
    with pytest.raises(ValueError):
        AsciiSeqCodec.encode("acgu", alphabet=Alphabet.DNA_ACGT)
    with pytest.raises(ValueError):
        AsciiSeqCodec.decode(frame, max_decoded_length=1)
    with pytest.raises(ValueError):
        AsciiSeqCodec.encode("ac", ref_seq="ac")


@pytest.mark.parametrize(
    "frame",
    [
        b"",
        b"bad",
        b"\xaa\x63\xbf\x40\x02\x01ac",
        b"\xaa\x63\xbf\x40\x01\x00ac",
        b"\xaa\x63\xbf\x40\x01\x01a?",
        b"\xaa\x63\xbf\x40\x01\x01AC",
        b"\xaa\x63\xbf\x40\x01\x01\xff",
    ],
)
def test_ascii_rejects_malformed_frames(frame: bytes) -> None:
    """Test ascii rejects malformed frames."""
    with pytest.raises(ValueError):
        AsciiSeqCodec.decode(frame)

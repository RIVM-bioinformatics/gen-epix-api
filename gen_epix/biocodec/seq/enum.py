"""Define sequence alphabets and identifiers used by biological codecs."""

from collections.abc import Mapping
from enum import Enum, IntEnum, unique
from types import MappingProxyType


@unique
class CodecId(IntEnum):
    """Identify a codec by its binary signature."""

    GZIP = 0x1F8B
    DNA_COMPACT = 0xAA63BF3E
    JDNA = 0xAA63BF3F
    # Reserved: 0xAA63BF40
    # Reserved: 0xAA63BF41
    # Reserved: 0xAA63BF42
    # Reserved: 0xAA63BF43
    # Reserved: 0xAA63BF44
    # Reserved: 0xAA63BF45
    # Reserved: 0xAA63BF46
    # Reserved: 0xAA63BF47
    # Reserved: 0xAA63BF48
    # Reserved: 0xAA63BF49
    # Reserved: 0xAA63BF4A
    # Reserved: 0xAA63BF4B
    # Reserved: 0xAA63BF4C
    # Reserved: 0xAA63BF4D
    # Reserved: 0xAA63BF4E
    # Reserved: 0xAA63BF4F
    # Reserved: 0xAA63BF50
    # Reserved: 0xAA63BF51
    # Reserved: 0xAA63BF52
    # Reserved: 0xAA63BF53


@unique
class RefSeqMode(Enum):
    """Describe whether a codec accepts a reference."""

    FORBIDDEN = 1
    OPTIONAL = 2
    REQUIRED = 3


@unique
class CodecParameter(IntEnum):
    """Identify an explicitly recorded codec parameter."""

    COMPRESSION_LEVEL = 1


@unique
class Alphabet(IntEnum):
    """Identify the permitted alphabet of a canonical sequence."""

    AUTO_DETECT = 0
    DNA_ACGT = 1
    DNA_ACGTN = 2
    DNA_IUPAC = 3
    RNA_ACGU = 4
    RNA_ACGUN = 5
    RNA_IUPAC = 6
    PROTEIN = 7
    PROTEIN_AMBIGUOUS = 8
    PROTEIN_STOP = 9
    PROTEIN_AMBIGUOUS_STOP = 10
    DNA_ACGT_GAPPED = 11
    DNA_ACGTN_GAPPED = 12
    DNA_IUPAC_GAPPED = 13
    RNA_ACGU_GAPPED = 14
    RNA_ACGUN_GAPPED = 15
    RNA_IUPAC_GAPPED = 16
    PROTEIN_GAPPED = 17
    PROTEIN_AMBIGUOUS_GAPPED = 18
    PROTEIN_STOP_GAPPED = 19
    PROTEIN_AMBIGUOUS_STOP_GAPPED = 20
    PROTEIN_EXTENDED = 21
    PROTEIN_EXTENDED_AMBIGUOUS = 22
    PROTEIN_EXTENDED_STOP = 23
    PROTEIN_EXTENDED_AMBIGUOUS_STOP = 24
    PROTEIN_EXTENDED_GAPPED = 25
    PROTEIN_EXTENDED_AMBIGUOUS_GAPPED = 26
    PROTEIN_EXTENDED_STOP_GAPPED = 27
    PROTEIN_EXTENDED_AMBIGUOUS_STOP_GAPPED = 28


_BASE_SYMBOLS = {
    Alphabet.DNA_ACGT: "acgt",
    Alphabet.DNA_ACGTN: "acgtn",
    Alphabet.DNA_IUPAC: "abcdghkmnrstvwy",
    Alphabet.RNA_ACGU: "acgu",
    Alphabet.RNA_ACGUN: "acgun",
    Alphabet.RNA_IUPAC: "abcdghkmnrsuvwy",
    Alphabet.PROTEIN: "acdefghiklmnpqrstvwy",
    Alphabet.PROTEIN_AMBIGUOUS: "abcdefghijklmnpqrstvwxyz",
    Alphabet.PROTEIN_STOP: "*acdefghiklmnpqrstvwy",
    Alphabet.PROTEIN_AMBIGUOUS_STOP: "*abcdefghijklmnpqrstvwxyz",
    Alphabet.PROTEIN_EXTENDED: "acdefghiklmnopqrstuvwy",
    Alphabet.PROTEIN_EXTENDED_AMBIGUOUS: "abcdefghijklmnopqrstuvwxyz",
    Alphabet.PROTEIN_EXTENDED_STOP: "*acdefghiklmnopqrstuvwy",
    Alphabet.PROTEIN_EXTENDED_AMBIGUOUS_STOP: "*abcdefghijklmnopqrstuvwxyz",
}

ALPHABET_SYMBOLS_MAP: Mapping[Alphabet, frozenset[str]] = MappingProxyType(
    {
        **{alphabet: frozenset(symbols) for alphabet, symbols in _BASE_SYMBOLS.items()},
        **{
            Alphabet(alphabet.value + (10 if alphabet.value <= 10 else 4)): frozenset(
                symbols + "-"
            )
            for alphabet, symbols in _BASE_SYMBOLS.items()
        },
    }
)

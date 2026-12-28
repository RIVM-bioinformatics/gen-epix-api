"""Bounded GZIP record-stream reader for the JDNA codec."""

from __future__ import annotations

import zlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gen_epix.biocodec.seq.jdna.jdna_seq_codec import JdnaSeqCodec


class RecordReader:  # pylint: disable=too-many-instance-attributes
    """Read one bounded GZIP member without inflating the complete stream."""

    # pylint: disable=protected-access

    def __init__(
        self,
        payload: bytes,
        decoded_length: int,
        *,
        codec: type[JdnaSeqCodec],
    ) -> None:
        """Initialize a bounded reader for a compressed record stream.

        Args:
            payload: GZIP-compressed record bytes.
            decoded_length: Expected number of decoded sequence bases.
            codec: Codec class that provides nucleotide decoding constants.
        """
        self.codec = codec
        self.payload = payload
        self.decompressor = zlib.decompressobj(wbits=31)
        self.position = 0
        self.buffer = bytearray()
        self.produced = 0
        self.decoded_length = decoded_length
        # A record costs at most one opcode and two 10-byte integers per base.
        self.maximum = 21 * decoded_length

    def _fill(self) -> None:
        """Inflate a bounded chunk into the record buffer.

        Raises:
            ValueError: If the gzip stream is invalid, truncated or too large.
        """
        if self.decompressor.unconsumed_tail:
            data = self.decompressor.unconsumed_tail
        else:
            data = self.payload[self.position : self.position + self.codec._CHUNK_SIZE]
            self.position += len(data)
        if not data:
            raise ValueError("Truncated GZIP payload")
        try:
            chunk = self.decompressor.decompress(
                data,
                min(self.codec._CHUNK_SIZE, self.maximum - self.produced + 1),
            )
        except zlib.error as error:
            raise ValueError("Invalid GZIP payload") from error
        self.produced += len(chunk)
        if self.produced > self.maximum:
            raise ValueError("Record stream exceeds decoded length bound")
        self.buffer.extend(chunk)
        if self.decompressor.eof and (
            self.decompressor.unused_data or self.position != len(self.payload)
        ):
            raise ValueError("Trailing GZIP payload data")

    def read(self, length: int, allow_eof: bool = False) -> bytes:
        """Read a complete record field, or an optional byte at member EOF.

        Raises:
            ValueError: If the GZIP stream or a record field is incomplete.
        """
        while len(self.buffer) < length and not self.decompressor.eof:
            self._fill()
        if len(self.buffer) < length:
            if allow_eof and not self.buffer:
                return b""
            raise ValueError("Truncated record")
        result = bytes(self.buffer[:length])
        del self.buffer[:length]
        return result

    def integer(self) -> int:
        """Read a canonical unsigned 64-bit LEB128 integer.

        Raises:
            ValueError: If the integer is truncated, overlong or out of range.
        """
        value = 0
        for index in range(10):
            byte = self.read(1)[0]
            if index == 9 and byte > 1:
                raise ValueError(self.codec._RECORD_INTEGER_TOO_LARGE_MESSAGE)
            value |= (byte & 127) << (7 * index)
            if not byte & 128:
                if index and byte == 0:
                    raise ValueError("Overlong record integer")
                return value
        raise ValueError(self.codec._RECORD_INTEGER_TOO_LARGE_MESSAGE)

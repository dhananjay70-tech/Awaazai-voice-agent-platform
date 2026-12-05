"""G.711 mu-law <-> 16-bit linear PCM, in pure Python (Python 3.13 removed the `audioop` module).

Telephone audio from Plivo is 8 kHz mu-law (`audio/x-mulaw;rate=8000`); the speech-to-text provider takes 8 kHz linear16, and the
text-to-speech providers are asked for 8 kHz audio that is returned to Plivo as mu-law. Tables are built once, so converting a
20 ms frame (160 samples) is a table lookup per sample.
"""

import sys
from array import array

_BIAS = 0x84
_CLIP = 32635


def _decode_byte(value: int) -> int:
    value = ~value & 0xFF
    sample = (((value & 0x0F) << 3) + _BIAS) << ((value & 0x70) >> 4)
    sample -= _BIAS
    return -sample if value & 0x80 else sample


def _encode_sample(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    sample = min(-sample if sample < 0 else sample, _CLIP) + _BIAS
    exponent = (sample >> 7).bit_length() - 1 if sample >> 7 else 0
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


_DECODE = [_decode_byte(i) for i in range(256)]
_ENCODE: list[int] | None = None  # 65536 entries, built on first use


def _encode_table() -> list[int]:
    global _ENCODE
    if _ENCODE is None:
        _ENCODE = [_encode_sample(s) for s in range(-32768, 32768)]
    return _ENCODE


def _little_endian(samples: array) -> array:
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def mulaw_to_pcm16(data: bytes) -> bytes:
    """Mu-law bytes -> little-endian signed 16-bit PCM (twice as many bytes)."""
    return _little_endian(array("h", [_DECODE[b] for b in data])).tobytes()


def pcm16_to_mulaw(data: bytes) -> bytes:
    """Little-endian signed 16-bit PCM -> mu-law bytes. `data` must hold whole samples (even length)."""
    if len(data) % 2:
        raise ValueError("PCM16 audio must contain whole 2-byte samples")
    samples = array("h")
    samples.frombytes(data)
    table = _encode_table()
    return bytes(table[s + 32768] for s in _little_endian(samples))


class PcmToMulaw:
    """Turns a STREAM of linear16 chunks (arbitrary split points, possibly starting with a WAV header) into mu-law bytes.

    Some TTS providers wrap PCM in a WAV container and some do not; the docs do not say which for every codec, so a leading
    RIFF/WAV header is detected and skipped, and a sample that straddles two chunks is carried over.
    """

    MAX_HEADER = 4096

    def __init__(self) -> None:
        self._carry = b""
        self._header: bytearray | None = bytearray()  # None once the start of the stream has been decided
        self.bytes_in = 0

    def feed(self, chunk: bytes) -> bytes:
        self.bytes_in += len(chunk)
        if self._header is not None:
            self._header += chunk
            if len(self._header) < 12:
                return b""
            if not self._header.startswith(b"RIFF"):
                chunk, self._header = bytes(self._header), None  # raw PCM: nothing to skip
            else:
                marker = self._header.find(b"data")
                if marker < 0 or len(self._header) < marker + 8:
                    if len(self._header) > self.MAX_HEADER:
                        raise ValueError("WAV header too long")
                    return b""
                chunk, self._header = bytes(self._header[marker + 8:]), None  # skip "data" + the 4-byte size
        data = self._carry + chunk
        usable = len(data) - (len(data) % 2)
        self._carry = data[usable:]
        return pcm16_to_mulaw(data[:usable]) if usable else b""

    def flush(self) -> bytes:
        """The end of the stream: release audio still held while waiting to see whether a WAV header was coming."""
        if self._header is None:
            return b""
        held, self._header = bytes(self._header), None
        if held.startswith(b"RIFF"):
            return b""  # a header with no audio after it
        return self.feed(held)

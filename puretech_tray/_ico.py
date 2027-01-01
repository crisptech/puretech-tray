# puretech-tray - (C) 2025 Crisp Tech
# Licensed under the MIT License

"""Decode one native-size ICO entry without Pillow."""

import struct
import zlib


def decode(data, size):
    """Prefer a larger entry on a tie, then the higher bit depth."""
    if not isinstance(size, int) or size <= 0:
        raise ValueError("size must be a positive integer")
    data = memoryview(data).cast("B")
    if len(data) < 6:
        raise ValueError("truncated ICO")
    reserved, kind, count = struct.unpack_from("<HHH", data)
    start = 6 + 16 * count
    if reserved or kind != 1 or not count or start > len(data):
        raise ValueError("invalid ICO directory")
    entries = []
    for i in range(count):
        w, h, _, _, _, depth, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + i * 16)
        w, h = w or 256, h or 256
        if not length or offset < start or offset + length > len(data):
            raise ValueError("invalid ICO entry bounds")
        entries.append(((abs(w - size), -w, -depth), w, h, offset, length))
    _, w, h, offset, length = min(entries, key=lambda entry: entry[0])
    image = data[offset:offset + length]
    if image[:8] == b"\x89PNG\r\n\x1a\n":
        return _png(image, w, h), w, h
    return _dib(image, w, h), w, h


def _dib(data, w, h):
    """Read a bottom-up 32-bit DIB. Legacy icons use the AND mask for alpha."""
    if len(data) < 40 or struct.unpack_from("<IiiHHI", data) != (40, w, 2 * h, 1, 32, 0):
        raise ValueError("expected a 32-bit uncompressed icon bitmap")
    end = 40 + 4 * w * h
    stride = ((w + 31) // 32) * 4
    if len(data) < end + h * stride:
        raise ValueError("truncated icon bitmap")
    out = bytearray()
    for row in reversed(range(h)):
        pos = 40 + row * w * 4
        out.extend(data[pos:pos + w * 4])
    out[0::4], out[2::4] = out[2::4], out[0::4]
    if not any(out[3::4]):
        for y in range(h):
            mask = end + (h - 1 - y) * stride
            for x in range(w):
                transparent = data[mask + x // 8] & (128 >> (x % 8))
                out[4 * (y * w + x) + 3] = 0 if transparent else 255
    return bytes(out)


def _paeth(a, b, c):
    p = a + b - c
    return min((a, b, c), key=lambda v: abs(p - v))


def _png(data, w, h):
    """Decode non-interlaced 8-bit RGB/RGBA PNGs within the directory dimensions."""
    pos = 8
    channels = None
    compressed = bytearray()
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[pos + 4:end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("invalid PNG chunk")
        payload = data[pos + 8:end]
        if kind == b"IHDR":
            if pos != 8 or length != 13:
                raise ValueError("invalid PNG header")
            pw, ph, depth, color, method, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            if (pw, ph, depth, method, filtering, interlace) != (w, h, 8, 0, 0, 0) or color not in (2, 6):
                raise ValueError("unsupported PNG format or dimensions")
            channels = 4 if color == 6 else 3
        elif not channels:
            raise ValueError("missing PNG header")
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            if length or end + 4 != len(data):
                raise ValueError("invalid PNG end")
            break
        elif kind == b"tRNS" or (kind != b"PLTE" and not kind[0] & 32):
            raise ValueError("unsupported PNG chunk")
        pos = end + 4
    else:
        raise ValueError("incomplete PNG")

    stride = w * channels
    expected = h * (stride + 1)
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(compressed, expected + 1)
    except zlib.error as exc:
        raise ValueError("invalid PNG compression") from exc
    if not decoder.eof or decoder.unused_data or len(raw) != expected:
        raise ValueError("invalid PNG pixel length")
    previous = bytearray(stride)
    out = bytearray()
    for pos in range(0, expected, stride + 1):
        mode = raw[pos]
        if mode > 4:
            raise ValueError("invalid PNG filter")
        row = bytearray(raw[pos + 1:pos + 1 + stride])
        for i in range(stride):
            left = row[i - channels] if i >= channels else 0
            above = previous[i]
            corner = previous[i - channels] if i >= channels else 0
            prediction = (_paeth(left, above, corner) if mode == 4
                          else (0, left, above, (left + above) // 2)[mode])
            row[i] = (row[i] + prediction) & 255
        if channels == 4:
            out.extend(row)
        else:
            for i in range(0, stride, 3):
                out.extend(row[i:i + 3])
                out.append(255)
        previous = row
    return bytes(out)

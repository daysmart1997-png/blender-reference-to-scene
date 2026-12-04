"""PNG container checks shared by the scene asset and animation validators."""
import hashlib
import struct
import zlib

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
THUMBNAIL = (192, 108)


def check_scanlines(header, chunks):
    width, height, depth, mode, _, _, interlace = header
    modes = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)),
             4: (2, (8, 16)), 6: (4, (8, 16))}
    if mode not in modes or depth not in modes[mode][1]:
        raise ValueError('unsupported PNG colour type or bit depth')
    channels = modes[mode][0]
    passes = ((0, 0, 1, 1),) if not interlace else (
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
    strides = []
    for x, y, dx, dy in passes:
        if x < width and y < height:
            cols, rows = (width-x+dx-1)//dx, (height-y+dy-1)//dy
            strides.append((1 + (cols*channels*depth+7)//8, rows))
    expected = sum(stride*rows for stride, rows in strides)
    inflater = zlib.decompressobj()
    consumed = position = scan = 0
    for data in chunks:
        while data:
            block = inflater.decompress(data, min(256*1024, expected-consumed+1))
            if consumed+len(block) > expected or inflater.unused_data:
                raise ValueError('excess PNG pixel data')
            while scan < len(strides) and position < consumed+len(block):
                if block[position-consumed] > 4:
                    raise ValueError('invalid PNG row filter')
                stride, rows = strides[scan]
                position += stride
                strides[scan] = (stride, rows-1)
                if rows == 1:
                    scan += 1
            consumed += len(block)
            data = inflater.unconsumed_tail
    if not inflater.eof or consumed != expected or scan != len(strides):
        raise ValueError('incomplete PNG pixel stream')


def png_contents(path, thumbnail=False, verify_pixels=False):
    """Check PNG framing and CRCs; optionally verify scanlines or read a fixed QA thumbnail."""
    digest = hashlib.sha256()
    chunks = []
    try:
        size = path.stat().st_size
        with path.open('rb') as stream:
            if stream.read(8) != PNG_SIGNATURE:
                raise ValueError('bad signature')
            header = None
            has_pixels = False
            seen_idat = ended_idat = palette = False
            while True:
                length, kind = struct.unpack('>I4s', stream.read(8))
                if length + 4 > size - stream.tell():
                    raise ValueError('truncated chunk')
                data = stream.read(length)
                crc, = struct.unpack('>I', stream.read(4))
                if zlib.crc32(data, zlib.crc32(kind)) != crc:
                    raise ValueError(f'{kind!r} checksum mismatch')
                if seen_idat and kind != b'IDAT':
                    ended_idat = True
                if header is None:
                    if kind != b'IHDR':
                        raise ValueError('missing header')
                    header = struct.unpack('>IIBBBBB', data)
                elif kind == b'IHDR':
                    raise ValueError('duplicate header')
                elif kind == b'PLTE':
                    depth, mode = header[2:4]
                    if (palette or seen_idat or mode in (0, 4) or
                            not 0 < length <= 768 or length % 3 or (mode == 3 and length // 3 > 2**depth)):
                        raise ValueError('invalid palette')
                    palette = True
                elif kind == b'IDAT':
                    if ended_idat or (header[3] == 3 and not palette):
                        raise ValueError('image data out of order or missing palette')
                    seen_idat = True
                    has_pixels = has_pixels or bool(data)
                    digest.update(data)
                    if thumbnail or verify_pixels:
                        chunks.append(data)
                elif kind == b'IEND':
                    if length or stream.tell() != size or not has_pixels:
                        raise ValueError('invalid image ending')
                    break
                elif not kind[0] & 32:
                    raise ValueError(f'unknown critical chunk {kind!r}')
        width, height, depth, mode, compression, filters, interlace = header
        if not width or not height or compression or filters or interlace not in (0, 1):
            raise ValueError('invalid image header')
        if verify_pixels:
            check_scanlines(header, chunks)
        if thumbnail:
            if (width, height) != THUMBNAIL or (depth, mode, interlace) != (8, 0, 0):
                raise ValueError('unexpected thumbnail format')
            raw = zlib.decompress(b''.join(chunks))
            stride = width + 1
            if len(raw) != stride * height or any(raw[::stride]):
                raise ValueError('invalid unfiltered thumbnail scanlines')
            return b''.join(raw[start + 1:start + stride] for start in range(0, len(raw), stride))
        return (width, height, depth, mode), digest.hexdigest()
    except (ValueError, OSError, struct.error, zlib.error) as error:
        raise ValueError(f'{path}: invalid PNG ({error})') from error

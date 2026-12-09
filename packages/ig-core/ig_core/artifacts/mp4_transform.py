"""Read the native video track matrix, which PyAV 16's remux API omits."""

from struct import unpack


def _boxes(file, start, end):
    while start + 8 <= end:
        file.seek(start)
        size, kind = unpack(">I4s", file.read(8))
        header = 8
        if size == 1:
            size, = unpack(">Q", file.read(8))
            header += 8
        elif size == 0:
            size = end - start
        if not header <= size <= end - start:
            raise ValueError("Invalid MP4 box size")
        yield kind, start + header, start + size
        start += size
    if start != end:
        raise ValueError("Incomplete MP4 box")


def track_matrix(file, size):
    """Locate the single video track's fixed-length 3×3 display matrix."""
    for kind, start, end in _boxes(file, 0, size):
        if kind != b"moov":
            continue
        for kind, start, end in _boxes(file, start, end):
            if kind != b"trak":
                continue
            scale = None
            is_video = False
            for kind, start, end in _boxes(file, start, end):
                if kind == b"tkhd":
                    file.seek(start)
                    version = file.read(1)
                    offset = {b"\x00": 40, b"\x01": 52}.get(version)
                    if offset is None or start + offset + 36 > end:
                        raise ValueError("Invalid MP4 track header")
                    scale = start + offset
                if kind == b"mdia":
                    for kind, start, end in _boxes(file, start, end):
                        if kind == b"hdlr" and start + 12 <= end:
                            file.seek(start + 8)
                            is_video = file.read(4) == b"vide"
            if is_video and scale is not None:
                file.seek(scale)
                return scale, file.read(36)
    raise ValueError("Missing MP4 video track matrix")

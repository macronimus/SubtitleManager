"""Stream the combined log as a single compressed text file."""
from typing import Iterable, Iterator
from zipfile import ZIP_DEFLATED, ZipFile


class _ZipBuffer:
    """A non-seekable target so ZipFile never rewrites bytes already sent."""

    def __init__(self):
        self.data = bytearray()

    def write(self, data: bytes) -> int:
        self.data.extend(data)
        return len(data)

    def flush(self) -> None:
        pass


def stream_log_zip(chunks: Iterable[bytes], filename: str) -> Iterator[bytes]:
    buffer = _ZipBuffer()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        with archive.open(filename, "w", force_zip64=True) as entry:
            for chunk in chunks:
                entry.write(chunk)
                if buffer.data:
                    yield bytes(buffer.data)
                    buffer.data.clear()
    # Closing the archive writes the last compressed block and central directory.
    yield bytes(buffer.data)

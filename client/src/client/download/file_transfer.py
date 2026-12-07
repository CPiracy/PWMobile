"""Stream a file to disk with optional byte progress."""

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

Progress = Callable[
    [str, int | None], AbstractContextManager[Callable[[int], None] | None]
]


class FileTransfer:
    """Write chunks from ADB or HTTP to a new file."""

    def __init__(self, track: Progress | None = None) -> None:
        """Configure optional progress reporting.

        Args:
            track: Context factory given the filename and expected byte count.
                It can provide a callback for the bytes written per chunk.
        """
        self._track = track

    def write(
        self, destination: Path, chunks: Iterable[bytes], size: int | None
    ) -> int:
        """Write chunks and report the byte count as they reach the file.

        Both transports can stream large files through this path with memory
        usage bounded by a chunk.

        Args:
            destination: Path of the new file.
            chunks: Source bytes in transfer order.
            size: Expected byte count, if the source provides it.

        Returns:
            Total bytes written.

        Raises:
            OSError: If the file cannot be created or written.
        """
        progress = (
            self._track(destination.name, size)
            if self._track
            else nullcontext()
        )
        written = 0
        with progress as update, destination.open("xb") as file:
            for chunk in chunks:
                count = file.write(chunk)
                written += count
                if update is not None:
                    update(count)
        return written

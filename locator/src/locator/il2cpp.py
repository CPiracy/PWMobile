"""il2cpp global-metadata.dat reading and writing primitives.

Pure functions over raw metadata bytes. No CLI, no I/O beyond the APK read.
The metadata format is Unity's il2cpp "global-metadata.dat": a 24-byte header
followed by a tables region (arrays of 32-bit pairs) and a data region (the
actual string/literal bytes). String literals are addressed two ways: by
scanning the string-literal table (heuristic, used by ``search``) or by
absolute offset into the data region (``data_offset + offset``), which is the
address space shared with ``dump.cs`` / ``stringliteral.json`` (used by
``verify`` and ``modify --offset``).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

METADATA_PATH = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
MAGIC = 0xFAB11BAF
_HEADER = struct.Struct("<IIIIII")


@dataclass(frozen=True)
class Header:
    """Parsed 24-byte global-metadata header.

    Attributes:
        magic: Magic constant; must be :data:`MAGIC`.
        version: il2cpp metadata version (31 for the target build).
        tables_offset: Offset of the tables region within the file.
        tables_size: Size in bytes of the tables region.
        data_offset: Offset of the data region within the file.
        data_size: Size in bytes of the data region.
    """

    magic: int
    version: int
    tables_offset: int
    tables_size: int
    data_offset: int
    data_size: int

    @classmethod
    def parse(cls, meta: bytes) -> Header:
        """Parse and validate the 24-byte header.

        Args:
            meta: Raw ``global-metadata.dat`` bytes.

        Returns:
            A populated :class:`Header`.

        Raises:
            ValueError: If the buffer is too short or the magic is wrong.
        """
        if len(meta) < _HEADER.size:
            raise ValueError("metadata buffer is shorter than the 24-byte header")
        magic, version, tables_offset, tables_size, data_offset, data_size = (
            _HEADER.unpack_from(meta, 0)
        )
        if magic != MAGIC:
            raise ValueError(f"unexpected global-metadata magic 0x{magic:08X}")
        return cls(magic, version, tables_offset, tables_size, data_offset, data_size)


def read_metadata(apk: str | Path) -> bytes:
    """Read the il2cpp metadata payload from an APK.

    Args:
        apk: Path to the APK file.

    Returns:
        Raw bytes of ``global-metadata.dat``.

    Raises:
        FileNotFoundError: If the APK or the metadata entry is missing.
    """
    with ZipFile(apk) as z:
        return z.read(METADATA_PATH)


def _table_bounds(meta: bytes, header: Header) -> tuple[int, int]:
    """Clamp the tables region to the actual file length."""
    start = header.tables_offset
    end = min(header.tables_offset + header.tables_size, len(meta))
    return start, end


def iter_hex_windows(meta: bytes, length: int = 32):
    """Yield every ``length``-byte all-hex window in the data region.

    A mask is a fixed-length hex string that may sit inside a longer hex run
    (the inbound mask is embedded in a 48-byte run), so a maximal-run regex
    cannot locate its start. Instead we slide a ``length``-byte window across
    the data region and yield every position where the window is entirely
    ASCII hex. The absolute offset is the window start in the file, which is
    the address ``verify`` and ``modify --offset`` expect.

    Args:
        meta: Raw metadata bytes.
        length: Window size in bytes (32 for the XOR masks).

    Yields:
        Tuples of ``(abs_offset, payload)`` where ``abs_offset`` is the file
        offset of the window start and ``payload`` is the ``length``-byte
        hex string.

    Raises:
        ValueError: If the header is malformed.
    """
    header = Header.parse(meta)
    data = meta[header.data_offset:header.data_offset + header.data_size]
    hex_digits = frozenset(b"0123456789ABCDEFabcdef")
    n = len(data)
    if n < length:
        return
    for start in range(n - length + 1):
        window = data[start:start + length]
        if all(b in hex_digits for b in window):
            yield header.data_offset + start, window


def read_at(meta: bytes, abs_offset: int) -> bytes:
    """Read bytes from the data region at an absolute offset.

    Args:
        meta: Raw metadata bytes.
        abs_offset: Absolute offset in the file (``data_offset + offset``).

    Returns:
        The bytes at that position, up to the end of the data region.

    Raises:
        ValueError: If ``abs_offset`` is outside the data region.
    """
    header = Header.parse(meta)
    if not (header.data_offset <= abs_offset < header.data_offset + header.data_size):
        raise ValueError(
            f"abs_offset 0x{abs_offset:X} is outside the data region "
            f"[0x{header.data_offset:X}, "
            f"0x{header.data_offset + header.data_size:X})"
        )
    end = min(abs_offset + 4096, header.data_offset + header.data_size)
    return meta[abs_offset:end]


def write_at(meta: bytes, abs_offset: int, new: bytes) -> bytes:
    """Return new metadata bytes with ``new`` written at ``abs_offset``.

    The length of the region is not changed: ``new`` overwrites exactly
    ``len(new)`` bytes starting at ``abs_offset``. For a 32-byte mask this
    keeps the string-literal table valid because the literal length is
    unchanged.

    Args:
        meta: Raw metadata bytes.
        abs_offset: Absolute offset in the file to overwrite.
        new: Replacement bytes.

    Returns:
        A new ``bytes`` object with the replacement applied.

    Raises:
        ValueError: If ``abs_offset`` (or the write range) is outside the
            data region.
    """
    header = Header.parse(meta)
    data_end = header.data_offset + header.data_size
    if not (header.data_offset <= abs_offset
            and abs_offset + len(new) <= data_end):
        raise ValueError(
            f"write range [0x{abs_offset:X}, 0x{abs_offset + len(new):X}) "
            f"is outside the data region "
            f"[0x{header.data_offset:X}, 0x{data_end:X})"
        )
    out = bytearray(meta)
    out[abs_offset:abs_offset + len(new)] = new
    return bytes(out)


def find_value(meta: bytes, value: bytes) -> list[int]:
    """Find all absolute offsets where ``value`` occurs in the data region.

    Args:
        meta: Raw metadata bytes.
        value: Byte pattern to search for.

    Returns:
        A list of absolute offsets (``data_offset + pos``), possibly empty.
    """
    header = Header.parse(meta)
    region = meta[header.data_offset:header.data_offset + header.data_size]
    offsets: list[int] = []
    start = 0
    while True:
        pos = region.find(value, start)
        if pos < 0:
            break
        offsets.append(header.data_offset + pos)
        start = pos + 1
    return offsets

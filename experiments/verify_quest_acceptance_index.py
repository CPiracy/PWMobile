"""Verify the documented Global v7 acceptance IDs against a numeric client catalog."""

import argparse
import hashlib
import json
import re
import stat
import tarfile
from collections import Counter
from pathlib import Path, PurePosixPath

INDEX = Path(__file__).resolve().parents[1] / "research" / "quest-server-acceptance-306.json"
METHODS = {
    "asserted_native",
    "fixed_native_receipt",
    "mixed_tcp_and_mounted_handler",
    "mounted_handler",
    "server_event_in_successful_run",
    "tcp",
    "turn_in",
}
PROFILES = {"historical", "linked-r5"}
RANGE = re.compile(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?")
SHA256 = re.compile(r"[0-9a-f]{64}")
HASH_BLOCK_SIZE = 1024 * 1024


def read_json(path):
    """Read the UTF-8 numerical export or acceptance index.

    Args:
        path: Local JSON file, optionally prefixed by a UTF-8 BOM.

    Returns:
        The decoded JSON data.

    Raises:
        OSError: The file cannot be read.
        ValueError: The file is not valid UTF-8 JSON.
    """
    return json.loads(path.read_text(encoding="utf-8-sig"))


def server_ids(catalog):
    """Read server IDs from a catalog keyed by ID with Boolean client flags.

    Args:
        catalog: Numerical catalog keyed by the decimal quest ID.

    Returns:
        The set of IDs marked as server quests by the catalog.

    Raises:
        ValueError: The catalog shape, ID, or flag is invalid.
    """
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError("Catalog must be a non-empty object keyed by quest ID")
    ids = set()
    for key, row in catalog.items():
        if not (RANGE.fullmatch(key) and key.isdecimal() and isinstance(row, dict) and type(row.get("client")) is bool):
            raise ValueError(f"Invalid catalog entry: {key}")
        if row["client"] is False:
            ids.add(int(key))
    return ids


def id_ranges(expression):
    """Expand comma-separated single IDs and inclusive ranges.

    Args:
        expression: Comma-separated decimal IDs or hyphenated ranges.

    Yields:
        A range of IDs for each term.

    Raises:
        ValueError: A term or its upper/lower ordering is invalid.
    """
    if not isinstance(expression, str):
        raise ValueError("Index group IDs must be a range string")
    for term in expression.split(","):
        match = RANGE.fullmatch(term)
        if match is None:
            raise ValueError(f"Invalid ID range: {term}")
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if last < first:
            raise ValueError(f"Invalid ID range: {term}")
        yield range(first, last + 1)


def index_counts(index):
    """Count occurrences and profile coverage for auditable receipt groups.

    Args:
        index: Decoded index mapping containing the version and receipt groups.

    Returns:
        Counters keyed by quest ID and by profile label, respectively.

    Raises:
        ValueError: A group has an unsupported method, profile, source or ID expression.
    """
    if not isinstance(index, dict) or index.get("version") != 1 or not isinstance(index.get("groups"), list):
        raise ValueError("Expected an acceptance index with version 1 and a list of groups")
    totals = Counter()
    by_profile = Counter()
    for row in index["groups"]:
        if not isinstance(row, dict) or row.get("method") not in METHODS or row.get("profile") not in PROFILES:
            raise ValueError("Index group must identify a supported method and profile")
        source_parts(row.get("source"))
        for interval in id_ranges(row.get("ids")):
            totals.update(interval)
            by_profile[row["profile"]] += len(interval)
    return totals, by_profile


def source_parts(source):
    """Split an archive reference into its physical path and optional tar member.

    Args:
        source: Index reference relative to the archive root.

    Returns:
        The physical path and member name, with an empty name for regular logs.

    Raises:
        ValueError: A path or member is empty, absolute, or contains parent traversal.
    """
    if not isinstance(source, str) or not source or "\\" in source or ":" in source:
        raise ValueError("Index sources must use archive-relative paths")
    pathname, separator, member = source.partition("!")
    components = (pathname, member) if separator else (pathname,)
    for name in components:
        path = PurePosixPath(name)
        if not path.parts or path.is_absolute() or ".." in path.parts or "!" in name:
            raise ValueError("Index sources must use archive-relative paths")
    return pathname, member


def file_in_archive(root, pathname):
    """Resolve the actual file without following links beyond the requested root.

    Args:
        root: Resolved local archive directory.
        pathname: Validated relative pathname within the archive.

    Returns:
        The resolved physical path and its byte size.

    Raises:
        OSError: The source is inaccessible or cannot be resolved.
        ValueError: The source is missing, escapes the archive, or is not a regular file.
    """
    try:
        path = (root / pathname).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"Archive source escapes root: {pathname}")
        info = path.stat()
    except FileNotFoundError as error:
        raise ValueError(f"Archive source is missing: {pathname}") from error
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Archive source is not a regular file: {pathname}")
    return path, info.st_size


def verify_contents(stream, observed_size, metadata, source):
    """Check the indexed size, then hash the corresponding bytes.

    Args:
        stream: Binary stream of the selected file or tar member.
        observed_size: Byte size from a file or tar member header.
        metadata: Index mapping containing size and SHA-256.
        source: Name of the artifact used in diagnostics.

    Raises:
        OSError: The stream cannot be read.
        ValueError: Integrity metadata is invalid or the stream size or digest differs.
    """
    if not isinstance(metadata, dict):
        raise ValueError(f"Archive integrity metadata is missing: {source}")
    size = metadata.get("size")
    expected = metadata.get("sha256")
    if type(size) is not int or size < 0 or not isinstance(expected, str) or not SHA256.fullmatch(expected):
        raise ValueError(f"Archive integrity metadata is invalid: {source}")
    if size != observed_size:
        raise ValueError(f"Archive source size mismatch: {source} (expected {size}, found {observed_size})")

    hasher = hashlib.sha256()
    remaining = size
    while remaining and (block := stream.read(min(HASH_BLOCK_SIZE, remaining))):
        hasher.update(block)
        remaining -= len(block)
    if remaining or stream.read(1):
        raise ValueError(f"Archive source size changed during read: {source}")
    if hasher.hexdigest() != expected:
        raise ValueError(f"Archive source SHA-256 mismatch: {source}")


def verify_source(root, row):
    """Check one regular artifact or a member of its verified tar.gz container.

    Args:
        root: Resolved local archive directory.
        row: Index group containing the path and its integrity metadata.

    Returns:
        The number of physical bytes checked from the archive directory.

    Raises:
        OSError: The file cannot be opened or read.
        tarfile.TarError: The container cannot be read as a tar archive.
        ValueError: The path, member type, size, or digest is invalid.
    """
    source = row["source"]
    pathname, member_name = source_parts(source)
    path, size = file_in_archive(root, pathname)
    metadata = row.get("container") if member_name else row
    with path.open("rb") as stream:
        verify_contents(stream, size, metadata, pathname)
        if not member_name:
            return size
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            try:
                member = archive.getmember(member_name)
            except KeyError as error:
                raise ValueError(f"Archive member is missing: {source}") from error
            if not member.isfile():
                raise ValueError(f"Archive member is not a regular file: {source}")
            with archive.extractfile(member) as content:
                verify_contents(content, member.size, row, source)
    return size


def verify_archive(index, root, selected_sources):
    """Verify all indexed sources or an explicitly selected subset.

    Args:
        index: Acceptance index with validated groups.
        root: Local archive directory supplied by the caller.
        selected_sources: Indexed references to select, empty to check everything.

    Returns:
        The number of unique references and their total size on disk.

    Raises:
        OSError: The archive directory or a selected file cannot be read.
        tarfile.TarError: A compressed archive cannot be decoded.
        ValueError: One or more source names, sizes or digests are invalid.
    """
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Archive root must be a directory: {root}")
    entries = {}
    for row in index["groups"]:
        source = row["source"]
        prior = entries.setdefault(source, row)
        if any(prior.get(key) != row.get(key) for key in ("size", "sha256", "container")):
            raise ValueError(f"Inconsistent archive integrity metadata: {source}")
    selected = set(selected_sources) if selected_sources else entries.keys()
    if unknown := selected - entries.keys():
        raise ValueError(f"Archive source is not indexed: {', '.join(sorted(unknown))}")
    return len(selected), sum(verify_source(root, entries[source]) for source in sorted(selected))


def mounted_server_ids(root):
    """Classify a locally mounted catalog with the normal CDN reader.

    Args:
        root: Client CDN root holding the localized numerical tables.

    Returns:
        The set of IDs the mounted catalog marks as server quests.

    Raises:
        OSError: A table cannot be read.
        ValueError: The catalog is missing, malformed or inconsistent.
    """
    from pwm.config.mission_catalog import read_mission_links

    links = read_mission_links(root)
    if not links:
        raise ValueError(f"No mission links found in {root}")
    return {key for key, (client, _, _) in links.items() if client is False}


def main():
    """Run the CLI against a local catalog and optional archive.

    Raises:
        SystemExit: The invocation, catalog, index or archive fails verification.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--catalog", type=Path, help="Local numerical evidence.json with client flags")
    inputs.add_argument("--cdn-root", type=Path, help="Directory holding the locally mounted CDN tables")
    parser.add_argument("--index", type=Path, default=INDEX, help="Acceptance index to verify")
    parser.add_argument("--archive-root", type=Path, help="Local archive root for optional SHA-256 verification")
    parser.add_argument("--archive-source", action="append", help="Indexed source to check; may be supplied repeatedly")
    args = parser.parse_args()
    if args.archive_source and args.archive_root is None:
        parser.error("--archive-source requires --archive-root")
    if args.catalog is None and args.cdn_root is None and args.archive_root is None:
        parser.error("Provide --catalog, --cdn-root, or --archive-root")
    catalog = None
    try:
        if args.catalog is not None:
            catalog = server_ids(read_json(args.catalog))
        elif args.cdn_root is not None:
            catalog = mounted_server_ids(args.cdn_root)
        index = read_json(args.index)
        totals, by_profile = index_counts(index)
    except (OSError, ValueError, TypeError) as error:
        parser.exit(2, f"{error}\n")
    errors = [("Duplicate server IDs in index", {key for key, count in totals.items() if count > 1})]
    if catalog is not None:
        errors.extend(
            (
                ("Missing server IDs", catalog - totals.keys()),
                ("Unknown or client-only IDs", totals.keys() - catalog),
            )
        )
    if messages := [f"{label}: {', '.join(map(str, sorted(ids)))}" for label, ids in errors if ids]:
        parser.exit(2, "\n".join(messages) + "\n")
    if args.archive_root is not None:
        try:
            count, size = verify_archive(index, args.archive_root, args.archive_source)
        except (OSError, ValueError, TypeError, tarfile.TarError) as error:
            parser.exit(2, f"{error}\n")
        print(f"Verified {count} archive sources ({size} bytes on disk)")
    if catalog is not None:
        print(
            f"Covered {len(catalog)} server IDs ({by_profile['historical']} historical, "
            f"{by_profile['linked-r5']} in the linked-r5 audit sample)"
        )


if __name__ == "__main__":
    main()

"""Read and edit typed TOML documents without flattening their formatting."""

import tomllib
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit
from pydantic import ValidationError
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import AoT, Comment, Table

from pwm.config.models import Model, Reward, RewardItem, Settings
from pwm.config.profile_fields import NullMarker
from pwm.config.scenario import JSON_NULL
from pwm.config.trade import SystemMarket


def _is_null_marker(value):
    """Distinguish a boolean null marker from a voucher worth one credit."""
    return isinstance(value, dict) and len(value) == 1 and value.get(JSON_NULL) is True


def _inline_nulls(value):
    """Keep the explicit null tag in the same position as a scalar."""
    if isinstance(value, list):
        return [_inline_nulls(item) for item in value]
    if isinstance(value, dict):
        if _is_null_marker(value):
            marker = tomlkit.inline_table()
            marker[JSON_NULL] = True
            return marker
        return {key: _inline_nulls(item) for key, item in value.items()}
    return value


def _leaves(data, prefix=()):
    """Walk full key paths without splitting arrays across documents.

    Args:
        data: Nested TOML mapping.
        prefix: Keys leading to this mapping.

    Yields:
        Full paths and leaf values, including explicitly empty tables.
    """
    for key, value in data.items():
        path = (*prefix, str(key))
        if isinstance(value, dict) and value and not _is_null_marker(value):
            yield from _leaves(value, path)
        else:
            yield path, value


def _source_path(data, detail):
    """Project validation errors onto TOML keys instead of union branch names.

    Args:
        data: Combined TOML values.
        detail: One structured Pydantic error.

    Returns:
        Path of the supplied value or missing field.
    """
    path = []
    for key in detail["loc"]:
        if isinstance(data, dict) and str(key) in data:
            data = data[str(key)]
        elif isinstance(data, list) and isinstance(key, int) and 0 <= key < len(data):
            data = data[key]
        else:
            continue
        path.append(str(key))
    if detail["type"] == "missing":
        path.append(str(detail["loc"][-1]))
    return tuple(path)


def _load(sources):
    """Combine source documents and validate the resulting settings.

    Standard files are read as plain values. The editing parser still provides
    compatibility and diagnostics for files rejected by the standard parser.

    Args:
        sources: UTF-8 bytes indexed by source path.

    Returns:
        The validated model and the source path for each editable leaf.

    Raises:
        ValueError: If parsing fails or definitions overlap.
    """
    merged, owners, sections = {}, {}, {}
    for file, raw in sources.items():
        try:
            text = raw.decode()
            try:
                values = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                values = tomlkit.parse(text).unwrap()
        except (TOMLKitError, UnicodeError) as error:
            raise ValueError(f"{file.name}: {file}: {error}") from error
        for path, value in _leaves(values):
            table = merged
            for i, key in enumerate(path, 1):
                prefix = path[:i]
                last = i == len(path) and (not isinstance(value, dict) or _is_null_marker(value))
                conflict = owners.get(prefix) or (sections.get(prefix) if last else None)
                if conflict is not None:
                    raise ValueError(f"{file.name}: Duplicate path {'.'.join(prefix)} in {conflict} and {file}")
                if last:
                    table[key] = value
                    owners[path] = file
                else:
                    sections[prefix] = file
                    table = table.setdefault(key, {})
    try:
        return Settings.model_validate(merged), owners
    except ValidationError as error:
        problems = []
        for detail in error.errors():
            if detail["loc"][-1:] == ("constrained-str",) and isinstance(detail["input"], (dict, list)):
                continue
            path = _source_path(merged, detail)
            prefix = path
            while prefix and prefix not in owners and prefix not in sections:
                prefix = prefix[:-1]
            file = owners.get(prefix) or sections.get(prefix) or next(iter(sources))
            problems.append(f"{file.name}: {file}: {'.'.join(path)}: {detail['msg']}")
        raise ValueError("\n".join(problems)) from error


def _rows(value, path=()):
    """Track model identity so reordered tables carry their comments.

    Args:
        value: Settings or one of its nested values.
        path: Field names and enclosing row identities.

    Yields:
        Each list's source path and original sequence of row objects.
    """
    if isinstance(value, Model):
        value = dict(value)
    if isinstance(value, list):
        yield path, tuple(value)
        for row in value:
            yield from _rows(row, (*path, id(row)))
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _rows(child, (*path, str(key)))


def _check_row_origins(original, current):
    """Reject aliased reward rows and transfers between separately annotated lists."""
    origins = {
        id(row): path for path, group in original.items() for row in group if isinstance(row, (Reward, RewardItem))
    }
    for path, group in current.items():
        for row in group:
            if isinstance(row, (Reward, RewardItem)):
                if origins.get(id(row), path) != path:
                    raise ValueError(f"{'.'.join(path[:3])}: use a new object for each reward or item row")
                origins[id(row)] = None


def _resize(node, original, current, key):
    """Delete removed rows and append fresh unlabelled rows before ordering them."""
    kind = {"items": RewardItem, "rewards": Reward}.get(key)
    if (
        kind is None
        or (not current and isinstance(node, AoT))
        or not all(type(row) is kind for row in (*original, *current))
    ):
        raise ValueError("Editing the number of array entries requires creating a new document")
    newline = node[-1].trivia.trail if isinstance(node, AoT) else None
    keep = {id(row) for row in current}
    if original and current and not any(id(row) in keep for row in original):
        raise ValueError("Cannot infer source comments for replaced rows")
    retained = list(original)
    for i in reversed(range(len(original))):
        if id(original[i]) not in keep:
            del node[i]
            del retained[i]
    known = {id(row) for row in retained}
    for row in current:
        if id(row) in known:
            continue
        data = row.model_dump(exclude_none=True, exclude_defaults=True)
        if isinstance(node, AoT):
            entry = tomlkit.table()
            entry.trivia.trail = newline
            entry.update(tomlkit.parse(_document(data, {}).as_string().replace("\n", newline)))
        else:
            entry = tomlkit.inline_table()
            entry.update(data)
        node.append(entry)
        retained.append(row)
    return retained


_REFERENCES = {
    "candidate_node_ids",
    "card_ids",
    "choices",
    "cleared_scenes",
    "defeat_targets",
    "editable_slots",
    "excluded_missions",
    "extra_scene",
    "firm_items",
    "followup_skill_ids",
    "guild_ids",
    "item_ids",
    "known_skills",
    "npcs",
    "phoenix_admission_roles",
    "party_instance_size",
    "party_floors",
    "prerequisite_any_of",
    "requires_any",
    "requires_defeated",
    "role_ids",
    "scene_activation",
    "slots",
    "start_professions",
    "unlock_missions",
}


def _reference_order(path, original, current):
    """Match scene paths and IDs by occurrence and embedded scenes by identity.

    Args:
        path: Profile field path, including identities of enclosing rows.
        original: Values from the last successful save.
        current: Edited values of the same length.

    Returns:
        Source indices for a permutation, or None for positional edits.

    Raises:
        ValueError: A replacement and a move cannot be distinguished.
    """
    if path[:2] != ("scenario", "profiles") or not (
        path[-1] in _REFERENCES
        or (path == ("scenario", "profiles", "quest") and all(isinstance(row, str) for row in (*original, *current)))
        or path[-2] in ("guild_rosters", "slots")
        or path[-2:] == ("auction", "items")
        or path[:-1] == ("scenario", "profiles", "system_market", "categories")
    ):
        return None

    def keys(rows):
        """Return distinct key types for scalar references and inline objects in rows."""
        return [row if isinstance(row, (str, int)) else (id(row),) for row in rows]

    before, after = keys(original), keys(current)
    if before == after:
        return None
    if Counter(before) != Counter(after):
        changed = [(a, b) for a, b in zip(before, after) if a != b]
        removed, added = zip(*changed)
        if set(removed).intersection(added) or any(isinstance(k, tuple) for k in (*removed, *added)):
            raise ValueError(f"Cannot infer source comments when moving and replacing {path[-1]} entries")
        return None
    positions = defaultdict(deque)
    for index, key in enumerate(before):
        positions[key].append(index)
    return [positions[key].popleft() for key in after]


def _reorder(node, order):
    """Move rows with their trailing comments while keeping separators in place.

    TOMLKit exposes comments attached to inline array entries only on its
    formatting groups. Keep that dependency here and reparse before saving.

    Args:
        node: TOML array of tables or inline objects.
        order: Original index of each row in the desired order.
    """
    values = [node[i] for i in order]
    if isinstance(node, AoT):
        for table in values[:-1]:
            if not table.as_string().endswith("\n"):
                table.add(tomlkit.ws(table.trivia.trail or "\n"))
        node[:] = values
        return
    groups = [node._value[node._index_map[i]] for i in range(len(node))]
    comments = [groups[i].comment for i in order]
    for i, value in enumerate(values):
        node[i] = value
        groups[i].comment = comments[i]


def _patch(node, current, rows, path):
    """Apply edits only to changed source values.

    Args:
        node: Parsed TOML node.
        current: Live model value.
        rows: Original row identities.
        path: Field names and enclosing row identities.

    Returns:
        Updated TOML node or a replacement scalar.

    Raises:
        ValueError: If a structural edit has no unambiguous source.
    """
    if current is None:
        raise ValueError("Removing an existing value requires creating a new document")
    if isinstance(current, NullMarker):
        if _is_null_marker(node):
            return node
        if isinstance(node, (dict, list)):
            raise ValueError("Replacing a structure with null requires creating a new document")
        return _inline_nulls(current.model_dump())
    if _is_null_marker(node) and (isinstance(node, Table) or isinstance(current, (Model, list, dict))):
        raise ValueError("Restructuring a null table requires creating a new document")
    if isinstance(current, list):
        original = rows[path]
        resized = len(current) != len(node)
        order = None if resized else _reference_order(path, original, current)
        if (
            resized
            or order is not None
            or (
                original
                and all(isinstance(row, (Model, dict, list)) for row in original)
                and any(a is not b for a, b in zip(original, current))
            )
        ):
            if isinstance(node, AoT):
                ambiguous = any(isinstance(item, Comment) for table in node for _, item in table.value.body)
            else:
                ambiguous = any(line.lstrip().startswith("#") for line in node.as_string().splitlines())
            if ambiguous:
                raise ValueError("Cannot infer the owner of a standalone comment when moving rows")
            if resized:
                original = _resize(node, original, current, path[-1])
            if order is None:
                indices = {id(row): i for i, row in enumerate(original)}
                if set(indices) != {id(row) for row in current} or len(indices) != len(current):
                    raise ValueError("Cannot infer source comments for replaced rows")
                order = [indices[id(row)] for row in current]
            _reorder(node, order)
        existing = {id(row) for row in rows[path]} if resized else None
        for i, row in enumerate(current):
            if existing is not None and id(row) not in existing:
                continue
            value = _patch(node[i], row, rows, (*path, id(row)))
            if value != node[i]:
                node[i] = value
        return node
    if isinstance(current, (Model, dict)):
        for key in node:
            child = getattr(current, key) if isinstance(current, Model) else current[key]
            value = _patch(node[key], child, rows, (*path, key))
            if value != node[key]:
                node[key] = value
        return node
    return current


def _lookup(model, path):
    """Find a typed value for an existing dotted TOML path.

    Args:
        model: Root settings.
        path: Sequence of TOML keys.

    Returns:
        The nested model, collection or scalar.
    """
    value = model
    for key in path:
        if value is None or isinstance(value, NullMarker):
            raise ValueError("Replacing a structure with null requires creating a new document")
        if isinstance(value, Model):
            value = getattr(value, key)
        else:
            value = value[int(key) if key.isdecimal() and key not in value else key]
    return value


def _document(data, labels, prefix=""):
    """Build TOML tables and inline item arrays for a newly created document.

    Args:
        data: Serialized settings.
        labels: Optional labels keyed by dotted numeric table path or item ID.
        prefix: Parent table name.

    Returns:
        A new table with annotated rows and unquoted numeric keys.
    """
    result = tomlkit.table()
    for key, value in data.items():
        name = f"{prefix}.{key}" if prefix else key
        if name == "scenario":
            value = tomlkit.item(_inline_nulls(value))
        elif isinstance(value, dict):
            value = _document(value, labels, name)
            if name in labels:
                value.comment(labels[name])
        elif key == "rewards":
            groups = tomlkit.aot()
            for group in value:
                groups.append(_document(group, labels, name))
            value = groups
        elif key in ("items", "materials"):
            rows = tomlkit.array()
            for row in value:
                entry = tomlkit.inline_table()
                entry.update(row)
                rows.add_line(entry, comment=labels.get(f"item.{row['id']}"))
            rows.add_line(indent="")
            value = rows
        result[key] = value
    return result


def _stage(file, raw, cleanup):
    """Prepare a replacement on the same filesystem and clean up even on a write failure."""
    with NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        temporary = Path(stream.name)
        cleanup.callback(temporary.unlink, missing_ok=True)
        stream.write(raw)
    return temporary


def _replace(file, expected, replacement):
    """Replace only the expected version, including during rollback."""
    if file.read_bytes() != expected:
        raise ValueError(f"{file.name}: File changed externally: {file}")
    replacement.replace(file)


class ConfigFiles:
    """Keep local settings and their source documents together for editing."""

    def __init__(self, sources: dict[Path, bytes]):
        """Validate source documents and keep their original bytes.

        Args:
            sources: Documents indexed by file path.
        """
        self.model, self.owners = _load(sources)
        self._sources = sources
        self._rows = dict(_rows(self.model))

    @classmethod
    def load(cls, paths: Iterable[Path]):
        """Read one or more files, independent of names and order.

        Bind relative paths on opening so later edits and profile lookups keep
        using the same documents even if the caller changes directories.

        Args:
            paths: Configuration files.

        Returns:
            An editable configuration.

        Raises:
            ValueError: For repeated files, invalid TOML, overlapping keys or invalid settings.
        """
        sources = {}
        for path in paths:
            file = Path(path).absolute()
            if file in sources:
                raise ValueError(f"{file.name}: Duplicate configuration file: {file}")
            sources[file] = file.read_bytes()
        return cls(sources)

    @classmethod
    def create(cls, path: Path, model: Settings, labels: dict[str, str] | None = None):
        """Generate a new document, leaving any existing file intact.

        Args:
            path: Destination.
            model: Desired settings.
            labels: Optional table and item labels such as loot.1 and item.4.

        Returns:
            A configuration backed by the new file.
        """
        data = model.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
        if labels and any("\n" in label or "\r" in label for label in labels.values()):
            raise ValueError("Comments must be a single line")
        raw = _document(data, labels or {}).as_string().encode()
        path = path.absolute()
        files = cls({path: raw})
        if files.model != model:
            raise ValueError("Generated TOML did not reproduce the settings")
        with path.open("xb") as stream:
            stream.write(raw)
        return files

    def save(self):
        """Validate and stage all edits before replacing affected files.

        Raises:
            ValueError: For invalid models, edits without an owner or concurrent changes.
        """
        Settings.model_validate(self.model.model_dump(warnings=False))
        rows = dict(_rows(self.model))
        _check_row_origins(self._rows, rows)
        docs = {file: tomlkit.parse(raw.decode()) for file, raw in self._sources.items()}
        for path, file in self.owners.items():
            parent = docs[file]
            for part in path[:-1]:
                parent = parent[part]
            key = path[-1]
            try:
                current = _lookup(self.model, path)
                value = _patch(parent[key], current, self._rows, path)
            except KeyError as error:
                raise ValueError(f"{file.name}: {file}: {'.'.join(path)} was removed") from error
            except ValueError as error:
                raise ValueError(f"{file.name}: {file}: {'.'.join(path)}: {error}") from error
            if value != parent[key]:
                parent[key] = value
        rendered = {file: doc.as_string().encode() for file, doc in docs.items()}
        parsed, _ = _load(rendered)
        expected_market = self.model.scenario.profiles.system_market
        saved_market = parsed.scenario.profiles.system_market
        if (
            isinstance(expected_market, SystemMarket)
            and isinstance(saved_market, SystemMarket)
            and expected_market.categories.keys() == saved_market.categories.keys()
            and tuple(expected_market.categories) != tuple(saved_market.categories)
        ):
            raise ValueError("Changing system_market category order requires creating a new document")
        if parsed != self.model:
            actual = dict(_leaves(parsed.model_dump(exclude_none=True)))
            for path, value in _leaves(self.model.model_dump(exclude_none=True)):
                if actual.get(path) != value:
                    raise ValueError(f"No source file for {'.'.join(path)}")
            raise ValueError("Configuration edits could not be preserved")
        with ExitStack() as cleanup, ExitStack() as rollback:
            staged = {}
            for file, raw in rendered.items():
                original = self._sources[file]
                if file.read_bytes() != original:
                    raise ValueError(f"{file.name}: File changed externally: {file}")
                if raw != original:
                    staged[file] = _stage(file, raw, cleanup), _stage(file, original, cleanup)
            for file, (temporary, backup) in staged.items():
                _replace(file, self._sources[file], temporary)
                rollback.callback(_replace, file, rendered[file], backup)
            rollback.pop_all()
        self._sources = rendered
        self._rows = rows

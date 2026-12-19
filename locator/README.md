# 👋🔐 locator

Locate and modify the XOR frame masks embedded in a Perfect World Mobile
(Global) APK.

## ❓ About

The client XOR-ciphers every non-plaintext game frame with a 32-byte ASCII
key. Two such keys ship inside the APK's il2cpp metadata
(`assets/bin/Data/Managed/Metadata/global-metadata.dat`): an **inbound** mask
(the server's send key, which the client uses to decrypt) and an
**outbound-bootstrap** mask (the client's initial send key). `locator` reads
them out of the APK, prints them for inspection, and can rewrite them in a
copy of the APK.

## 🩹 Features

- **`search`** — scan the metadata for every 32-byte uppercase-hex window and
  print them as JSON (`{offset: value}`). Chain-aware: consecutive offsets form
  a chain, and `--shift N` keeps only entries at position `N` in their chain
  (`--shift 0` = chain starts and lone entries, the clean non-shifted spots).
- **`verify`** — print the raw 32-char value at a given offset (bare string,
  paste-able into a config file).
- **`modify`** — replace a mask by offset or by value match, repack the APK,
  and sign it (v1+v2). A throwaway keystore is generated on the fly unless
  `--sign` is given.

## 🖥️ Host requirements

`locator` is a Python 3.12+ project managed with [uv](https://docs.astral.sh/uv/).

| Requirement | Used by | Notes |
|---|---|---|
| Python ≥ 3.12 | interpreter | `uv` manages it via `.python-version` |
| `uv` | project runner | installs deps into `.venv` |
| Android build-tools | `modify` (signing) | `apksigner` and `keytool` |

`search` and `verify` need **only** Python — no Android tooling. `modify`
signs the output APK and therefore requires the Android build-tools binaries
`apksigner` and `keytool`. They are located in this order:

1. `$ANDROID_HOME/build-tools/*/` (highest version first), or
2. `$PATH`.

If neither is found, `modify` fails with a message naming the missing binary
and the paths searched. Set `ANDROID_HOME` to your SDK root (the directory
that contains `build-tools/`), or put the build-tools bin directory on
`$PATH`.

`keytool` is part of the JDK; `apksigner` ships in
`$ANDROID_HOME/build-tools/<ver>/`. A typical SDK layout:

```
$ANDROID_HOME/
  build-tools/
    36.0.0/
      apksigner
      zipalign
  ...
```

## 📦 Installation

```sh
cd locator
uv sync            # creates .venv and installs typer + dev deps
```

The console script is `locator`. Run it through `uv run` (keeps the project
venv active) or activate the venv and call it directly.

## 🚀 Usage

The APK path is a required first argument on every command, followed by the
subcommand:

```
locator <apk> search
locator <apk> verify <offset>
locator <apk> modify <output.apk> [options]
```

Offsets are absolute file offsets within `global-metadata.dat`, in the form
`0x…` (hex) or decimal. The offsets printed by `search` are the same addresses
accepted by `verify` and `modify --offset`.

### search

Print all uppercase 32-hex mask candidates as JSON, ordered by offset.

```sh
uv run locator game.apk search
```

Example output (abridged):

```json
{
  "0x446B8": "989EDC24483C4C7B8601B2EA1C349B23",
  "0x4BEB8": "C9EF44D1DF0376E22168B191D348598D",
  ...
}
```

The data region holds other 32-hex windows (table data and shifts), so the
output is a **candidate list**; select the real mask by value. Consecutive
offsets form a chain (a hex run viewed at each start position). Use `--shift`
to filter by position within the chain:

```sh
# Only chain starts and lone entries (the clean, non-shifted spots).
uv run locator game.apk search --shift 0

# Entries that are the 2nd in their chain (rarely useful).
uv run locator game.apk search --shift 1
```

`--shift 0` is the usual way to get a short list of candidate masks: it drops
the shifted windows and keeps the start of each consecutive run. On the
reference build it reduces the candidate list to a handful of entries,
including both real masks.

### verify

Print the raw value at an offset as a bare 32-character string (no JSON), so
it can be pasted directly into a config file or another tool.

```sh
uv run locator game.apk verify 0x446B8
# 989EDC24483C4C7B8601B2EA1C349B23
```

`verify` exits non-zero with a message if the offset does not hold an uppercase
32-hex value (for example, after a mask has been zeroed).

### modify

Replace a mask, write the result to a new APK, and sign it.

```sh
# By offset (write 32 zero bytes = plaintext in that direction).
uv run locator game.apk modify out.apk --offset 0x4BEB8 --new 00000000000000000000000000000000

# By value match (find the literal, must occur exactly once).
uv run locator game.apk modify out.apk --old 989EDC24483C4C7B8601B2EA1C349B23 --new 00000000000000000000000000000000

# By offset, checking the current value first (safety against overwriting the
# wrong 32 bytes).
uv run locator game.apk modify out.apk --offset 0x4BEB8 --old C9EF44D1DF0376E22168B191D348598D --new 00000000000000000000000000000000
```

Target selection: provide `--offset` and/or `--old`. At least one is required.
`--offset` alone writes at that address; `--old` alone finds the value (must be
unique); both together verify the value at the offset before writing. `--new`
is always required and must be exactly 32 characters.

Signing options:

| Option | Meaning |
|---|---|
| `--sign <keystore>` | Sign with this keystore (PKCS12 or JKS). |
| `--pass <password>` | Keystore/key password. Required with `--sign` unless the keystore uses an empty password. |
| _(omitted)_ | A throwaway PKCS12 keystore is generated for the call and deleted afterwards; a random password is used. |

The output APK is signed with v1+v2 (v3 where the toolchain supports it), so
it installs on modern Android. Verify with:

```sh
apksigner verify -v out.apk
```

## ⚙️ How it works

`global-metadata.dat` is a Unity il2cpp metadata file: a 24-byte header
(magic `0xFAB11BAF`, version, tables/data offsets and sizes) followed by a
tables region and a data region. The XOR masks are 32-byte ASCII hex strings
stored in the data region. Because the il2cpp string-literal heap is not
addressed by a single published table across versions, and because a mask can
sit inside a longer hex run, `locator` slides a 32-byte window across the data
region and keeps the all-uppercase windows, deduplicated by value. The
resulting offsets are absolute file offsets, shared by `search`, `verify`, and
`modify --offset`.

Setting a mask to 32 zero bytes turns that direction's XOR into the identity
(plaintext), which is useful for lab builds where the server supplies the mask
out-of-band. `modify` is a standalone capability; it is not wired into any
client build.

## 🧑‍💻 Development

```sh
uv sync                # install deps + dev group (pytest, ruff)
uv run pytest          # run the test suite
uv run ruff check src  # lint
```

The test suite covers the metadata core on synthetic bytes and on a real
APK, the repack/signing path, and the CLI argument contract. Signing tests
that need the Android build-tools are skipped when `ANDROID_HOME` is not set.

## 🗂️ Layout

```
locator/
  pyproject.toml        # project metadata, deps, console script
  src/locator/
    __init__.py         # re-exports the Typer app
    il2cpp.py           # metadata read/write primitives
    masks.py            # mask classification and chain/shift logic
    patch.py            # APK repack and signing
    cli.py              # Typer CLI (search / verify / modify)
  tests/
    test_il2cpp.py      # core: header, windows, read/write, find
    test_patch.py       # repack, signing binary lookup, strip signature
    test_cli.py         # CLI contract and output shapes
```

## ⚠️ Disclaimer

This tool is provided as-is for personal use on APKs you have the right to
modify. Use it at your own risk; the author is not responsible for any issues,
including violations of a service's terms that could lead to account actions.

## 📜 License

See [LICENSE](../LICENSE) at the repository root.

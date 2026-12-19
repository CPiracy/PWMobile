"""APK repacking and signing.

Repacking swaps the ``global-metadata.dat`` entry inside a copy of the APK,
preserving every other entry's bytes and compression. Signing uses the
Android build-tools binaries ``keytool`` (to generate a throwaway keystore
when none is supplied) and ``apksigner`` (v1+v2 signature). The binaries are
located under ``$ANDROID_HOME/build-tools/*/`` first, then on ``$PATH``; a
clear error names the missing binary if neither is found.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from locator.il2cpp import METADATA_PATH


def repack(apk: str | Path, output: str | Path, metadata: bytes) -> Path:
    """Write a new APK identical to ``apk`` except for the metadata entry.

    Args:
        apk: Source APK.
        output: Destination APK path (overwritten if present).
        metadata: Replacement bytes for ``global-metadata.dat``.

    Returns:
        The output path as a :class:`Path`.

    Raises:
        FileNotFoundError: If the source APK is missing or has no metadata
            entry.
    """
    apk = Path(apk)
    output = Path(output)
    if not apk.exists():
        raise FileNotFoundError(f"source APK not found: {apk}")
    with ZipFile(apk) as zin:
        names = zin.namelist()
        if METADATA_PATH not in names:
            raise FileNotFoundError(f"{METADATA_PATH} not present in {apk}")
        infos = {i.filename: i for i in zin.infolist()}
        with ZipFile(output, "w") as zout:
            for name in names:
                payload = metadata if name == METADATA_PATH else zin.read(name)
                zout.writestr(infos[name], payload,
                              compress_type=infos[name].compress_type)
    return output


def _find_build_tool(name: str) -> str:
    """Locate an Android build-tools binary.

    Args:
        name: Binary name, e.g. ``apksigner`` or ``keytool``.

    Returns:
        Absolute path to the binary.

    Raises:
        FileNotFoundError: With a message naming the binary and the places
            searched, if it cannot be found.
    """
    android_home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if android_home:
        bt = Path(android_home) / "build-tools"
        if bt.is_dir():
            candidates = sorted(bt.glob("*/" + name), reverse=True)
            if candidates:
                return str(candidates[0])
    found = shutil.which(name)
    if found:
        return found
    searched = [f"$ANDROID_HOME/build-tools/*/{name}"]
    if android_home:
        searched[0] = f"{android_home}/build-tools/*/{name}"
    searched.append("$PATH")
    raise FileNotFoundError(
        f"required Android build tool '{name}' not found; searched "
        f"{' and '.join(searched)}. Set ANDROID_HOME to an SDK that contains "
        f"build-tools, or put '{name}' on PATH."
    )


def _generate_temp_keystore(passwd: str) -> tuple[Path, str]:
    """Generate a throwaway keystore and key with ``keytool``.

    Args:
        passwd: Key and keystore password to use.

    Returns:
        ``(keystore_path, alias)``. The caller is responsible for deleting
        the keystore.

    Raises:
        FileNotFoundError: If ``keytool`` is not available.
        subprocess.CalledProcessError: If ``keytool`` fails.
    """
    keytool = _find_build_tool("keytool")
    fd, ks_path = tempfile.mkstemp(prefix="locator-ks-", suffix=".p12")
    os.close(fd)
    os.unlink(ks_path)  # keytool refuses to create into an existing empty file
    alias = "locator"
    subprocess.run(
        [
            keytool, "-genkeypair",
            "-keystore", ks_path,
            "-storetype", "PKCS12",
            "-alias", alias,
            "-keyalg", "RSA", "-keysize", "2048",
            "-validity", "1",
            "-storepass", passwd, "-keypass", passwd,
            "-dname", "CN=Locator Temp,O=Locator,C=US",
        ],
        check=True,
        capture_output=True,
    )
    return Path(ks_path), alias


def sign(apk: str | Path, key: str | Path | None = None,
         password: str | None = None) -> None:
    """Sign ``apk`` in place (v1+v2) with ``apksigner``.

    Args:
        apk: APK to sign (modified in place).
        key: Optional keystore path. If omitted, a throwaway keystore is
            generated for the duration of the call and deleted afterwards.
        password: Keystore/key password. If omitted with a generated
            keystore, a random password is used. If omitted with a user
            keystore, the caller must have a default (empty) password or
            provide one.

    Raises:
        FileNotFoundError: If ``apksigner`` (or ``keytool`` for a generated
            keystore) is not found.
        subprocess.CalledProcessError: If a signing step fails; stderr is
            surfaced.
    """
    apksigner = _find_build_tool("apksigner")
    apk = Path(apk)
    temp_ks: Path | None = None
    if key is None:
        if password is None:
            password = f"locator-{secrets.token_hex(8)}"
        temp_ks, alias = _generate_temp_keystore(password)
    else:
        key = Path(key)
        if not key.exists():
            raise FileNotFoundError(f"keystore not found: {key}")
        alias = "locator"  # best-effort; apksigner picks the single entry
    try:
        with tempfile.TemporaryDirectory(prefix="locator-sign-") as td:
            unsigned = Path(td) / apk.name
            shutil.copy2(apk, unsigned)
            # Strip any existing signature so apksigner starts clean.
            _strip_signature(unsigned)
            out = Path(td) / (apk.stem + "-signed.apk")
            cmd = [
                apksigner, "sign",
                "--ks", str(key if key is not None else temp_ks),
                "--ks-key-alias", alias,
                "--ks-pass", f"pass:{password}",
                "--key-pass", f"pass:{password}",
                "--out", str(out),
                str(unsigned),
            ]
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if proc.returncode != 0:
                raise subprocess.CalledProcessError(
                    proc.returncode, cmd, output=proc.stdout,
                    stderr=proc.stderr,
                )
            shutil.move(str(out), apk)
    finally:
        if temp_ks is not None and temp_ks.exists():
            temp_ks.unlink(missing_ok=True)


def _strip_signature(apk: Path) -> None:
    """Remove ``META-INF`` signature entries from ``apk`` in place."""
    with ZipFile(apk) as z:
        names = z.namelist()
        keep = [n for n in names if not n.startswith("META-INF/")]
        if len(keep) == len(names):
            return
        infos = {i.filename: i for i in z.infolist()}
        payloads = {n: z.read(n) for n in keep}
    with ZipFile(apk, "w") as zout:
        for name in keep:
            zout.writestr(infos[name], payloads[name],
                          compress_type=infos[name].compress_type)

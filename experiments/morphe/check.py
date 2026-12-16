"""Check the label-only patch on a locally built APK."""

import hashlib
import re
import subprocess
import sys
import zipfile


def content(path):
    """Hash every non-signature payload.

    Args:
        path: Local APK file.

    Returns:
        Mapping of relative path to SHA-256 digest.
    """
    with zipfile.ZipFile(path) as apk:
        if len(apk.namelist()) != len(set(apk.namelist())):
            raise ValueError(f"Duplicate APK entry in {path}")
        return {
            name: hashlib.sha256(apk.read(name)).digest()
            for name in apk.namelist()
            if not re.fullmatch(r"META-INF/(MANIFEST.MF|[^/]+\.(RSA|SF|DSA|EC))", name)
        }


def verify(aapt, source, output):
    """Compare executable inputs and check both launcher labels.

    Args:
        aapt: Build Tools aapt2 executable.
        source: Original APK.
        output: Test-signed copy.

    Raises:
        ValueError: Unexpected files, version, permissions or labels.
    """
    before, after = content(source), content(output)
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    if changed != {"AndroidManifest.xml", "resources.arsc"}:
        raise ValueError(f"Unexpected changes: {sorted(changed)}")
    reports = [subprocess.check_output([aapt, "dump", "badging", path], encoding="utf-8") for path in (source, output)]
    original, patched = reports
    if original.splitlines()[0] != patched.splitlines()[0]:
        raise ValueError("Package or version changed")
    for line in ("application-label:'PWM Lab'", "application-label-ru:'PWM Лаб'"):
        if line not in patched.splitlines():
            raise ValueError(f"Missing {line}")
    permissions = [{line for line in report.splitlines() if line.startswith("uses-permission")} for report in reports]
    if permissions[0] != permissions[1] or ("name='lab.pwm.dialog'" in patched and permissions[1]):
        raise ValueError("Unexpected permissions")
    launchers = [re.findall(r"^launchable-activity: name='([^']+)'", report, re.MULTILINE) for report in reports]
    expected = [["lab.pwm.dialog.Intro"], ["lab.pwm.dialog.Lab"]]
    if "name='lab.pwm.dialog'" in patched:
        if launchers != expected:
            raise ValueError(f"Unexpected practice launcher: {launchers}")
    elif not launchers[0] or launchers[0] != launchers[1]:
        raise ValueError(f"Unexpected change of launcher: {launchers}")
    print(patched.splitlines()[0], "labels and payload OK")


if __name__ == "__main__":
    verify(*sys.argv[1:])

"""Check an isolated package and icon on a locally built APK."""

import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path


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


def verify_manifest(original, patched, source_id, target_id):
    """Compare the complete Global manifest apart from build line numbers."""
    expected = []
    observed = re.sub(r" \(line=\d+\)", "", patched).splitlines()
    for line in re.sub(r" \(line=\d+\)", "", original).splitlines():
        if (
            "A: package=" in line
            or "android:authorities(" in line
            or ("android:name(" in line and f'"{source_id}.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"' in line)
        ):
            line = line.replace(f'"{source_id}.', f'"{target_id}.').replace(f'"{source_id}"', f'"{target_id}"')
        if "android:authorities(" in line:
            line = line.replace(
                "com.facebook.app.FacebookContentProvider435293627219396", f"{target_id}.FacebookContentProvider"
            )
        expected.append(line)

    def without_icon(lines):
        """Normalize only the numeric icon reference before comparing manifests.

        Args:
            lines: Output of aapt2 with build-specific line numbers removed.

        Returns:
            Manifest lines with icon resource numbers removed.
        """
        return [re.sub(r"(:icon\(0x01010002\)=@)0x[0-9a-f]+", r"\1", line) for line in lines]

    if without_icon(expected) != without_icon(observed):
        raise ValueError("Unexpected manifest change")


def verify(aapt, source, output, expected_package, patch=None, flag=None, directory=None):
    """Check that the only new resource is the launcher icon.

    Args:
        aapt: Build Tools aapt2 executable.
        source: Original APK.
        output: Test-signed copy.
        expected_package: Application ID required by the exercise.
        flag: Explicit opt-in for the local HTTPS launcher.
        directory: Compiled lesson inputs.
        patch: Optional expansion file whose assets must be in the resulting APK.

    Raises:
        ValueError: Unexpected files, version, permissions, icon or labels.
    """
    before, after = content(source), content(output)
    icon = "res/drawable/pwm_lab_icon.xml"
    if patch is not None:
        assets = content(patch)
        assets.pop("unity_obb_guid", None)
        if len(assets) != 32881 or before.keys() & assets.keys() or any(not k.startswith("assets/") for k in assets):
            raise ValueError("Unexpected patch contents")
        before.update(assets)
    if flag is not None:
        if flag != "--entry" or not directory or not patch:
            raise ValueError("Invalid lesson arguments")
        level = Path(directory) / "level0"
        if level.is_file():
            before["assets/bin/Data/level0"] = hashlib.sha256(level.read_bytes()).digest()
        before["assets/pwm/CG_FIRST.mp4"] = before.pop("assets/CG_FIRST.mp4")
        for name, file in (("classes7.dex", "classes.dex"), ("assets/pwm/ca.pem", "ca.pem")):
            with open(f"{directory}/{file}", "rb") as stream:
                before[name] = hashlib.sha256(stream.read()).digest()
        with zipfile.ZipFile(output) as apk:
            resources = apk.read("resources.arsc")
            if (
                resources.count(b"http://127.0.0.1:19547/pwm-res-v01") != 1
                or b"patch.playperfectworld.com" in resources
            ):
                raise ValueError("Wrong lesson CDN")
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    if changed != {"AndroidManifest.xml", "resources.arsc", icon} or icon in before or icon not in after:
        raise ValueError(f"Unexpected changes: {sorted(changed)}")

    reports = [subprocess.check_output([aapt, "dump", "badging", path], encoding="utf-8") for path in (source, output)]
    original, patched = reports
    package = original.splitlines()[0]
    source_id = re.match(r"package: name='([^']+)'", package).group(1)
    expected_header = package.replace(f"'{source_id}'", f"'{expected_package}'", 1)
    if source_id == expected_package or expected_header != patched.splitlines()[0]:
        raise ValueError("Unexpected package or version")
    labels = [[line for line in report.splitlines() if line.startswith("application-label")] for report in reports]
    if not labels[0] or labels[0] != labels[1]:
        raise ValueError("Launcher labels changed")
    icons = re.findall(r"^application-icon-\d+:'([^']+)'", patched, re.MULTILINE)
    if set(icons) != {icon} or f"icon='{icon}'" not in patched:
        raise ValueError("Unexpected icon")
    permissions = [{line for line in report.splitlines() if line.startswith("uses-permission")} for report in reports]
    permission = ".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'"
    permissions[0] = {
        line.replace(f"'{source_id}{permission}", f"'{expected_package}{permission}") for line in permissions[0]
    }
    if permissions[0] != permissions[1] or (source_id == "lab.pwm.dialog" and permissions[1]):
        raise ValueError("Unexpected permissions")
    launchers = [re.findall(r"^launchable-activity: name='([^']+)'", report, re.MULTILINE) for report in reports]
    if source_id == "lab.pwm.dialog":
        if launchers != [["lab.pwm.dialog.Intro"], ["lab.pwm.dialog.Lab"]]:
            raise ValueError(f"Unexpected practice launcher: {launchers}")
    elif flag:
        if launchers != [["com.wanmei.pwim.UnityPlayerActivity"], ["lab.pwm.dialog.Start"]]:
            raise ValueError(f"Unexpected lesson launcher: {launchers}")
    elif not launchers[0] or launchers[0] != launchers[1]:
        raise ValueError(f"Unexpected change of launcher: {launchers}")
    else:
        manifests = [
            subprocess.check_output([aapt, "dump", "xmltree", apk, "--file", "AndroidManifest.xml"], encoding="utf-8")
            for apk in (source, output)
        ]
        verify_manifest(*manifests, source_id, expected_package)
    print(patched.splitlines()[0], len(labels[0]), "unchanged labels, icon and payload OK")


if __name__ == "__main__":
    verify(*sys.argv[1:])

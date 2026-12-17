"""Exercise the checks on synthetic ZIPs without a device or SDK."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from check import verify, verify_manifest

PACKAGE = "package: name='lab.pwm.dialog' versionCode='1' versionName='1.0'\n"
TARGET = "lab.pwm.practice"
LABELS = "application-label:'Offline practice'\napplication-label-ru:'Учебный режим'\n"
ICON = "res/drawable/pwm_lab_icon.xml"
INTRO = "launchable-activity: name='lab.pwm.dialog.Intro'\n"
FORMS = "launchable-activity: name='lab.pwm.dialog.Lab'\n"
ORIGINAL = PACKAGE + LABELS + INTRO
PATCHED = (
    PACKAGE.replace("lab.pwm.dialog", TARGET)
    + LABELS
    + FORMS
    + f"application-icon-160:'{ICON}'\napplication: label='Offline practice' icon='{ICON}'\n"
)


class IdentityCheckTest(unittest.TestCase):
    """Reject no-ops, unintended changes and broken localization."""

    def setUp(self):
        """Create two small, disposable package fixtures."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.before = Path(folder.name) / "before.apk"
        self.after = Path(folder.name) / "after.apk"
        for path in (self.before, self.after):
            with ZipFile(path, "w") as archive:
                archive.writestr("AndroidManifest.xml", path.name)
                archive.writestr("resources.arsc", path.name)
                archive.writestr("classes.dex", "unchanged")
                if path == self.after:
                    archive.writestr(ICON, "vector")

    def test_allowed_changes(self):
        """Accept only the new ID, drawable and expected launcher."""
        with patch("check.subprocess.check_output", side_effect=[ORIGINAL, PATCHED]):
            verify("aapt2", self.before, self.after, TARGET)

    def test_unchanged_or_extra_payload(self):
        """Catch a skipped patch and an unexpected file without running aapt2."""
        with self.assertRaisesRegex(ValueError, "Unexpected changes"):
            verify("aapt2", self.before, self.before, TARGET)
        with ZipFile(self.after, "a") as archive:
            archive.writestr("classes2.dex", "unexpected")
        with self.assertRaisesRegex(ValueError, "classes2.dex"):
            verify("aapt2", self.before, self.after, TARGET)

    def test_bad_metadata(self):
        """Reject a changed label, incomplete icon set, extra permission or wrong launcher."""
        for report in (
            PATCHED.replace("1.0", "1.1"),
            PATCHED.replace(TARGET, "lab.pwm.dialog"),
            PATCHED.replace("Учебный режим", "PWM"),
            PATCHED.replace(LABELS, ""),
            PATCHED.replace(FORMS, INTRO),
            PATCHED.replace(ICON, "res/drawable/unknown.xml"),
            PATCHED + "application-icon-240:'res/drawable/other.xml'",
            PATCHED + "uses-permission: name='android.permission.INTERNET'",
        ):
            with self.subTest(report=report), patch("check.subprocess.check_output", side_effect=[ORIGINAL, report]):
                with self.assertRaises(ValueError):
                    verify("aapt2", self.before, self.after, TARGET)

    def test_manifest(self):
        """Keep component exports, permission level and external authorities intact."""
        original = """A: package="test.owner"
A: android:name(0x01010003)="test.owner.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
A: android:protectionLevel(0x01010009)=0x00000002
A: android:exported(0x01010010)=false
A: android:authorities(0x01010018)="test.owner.files"
A: android:authorities(0x01010018)="external.files"
A: android:icon(0x01010002)=@0x7f0800a1"""
        patched = original.replace("test.owner", TARGET).replace("0x7f0800a1", "0x7f0801d0")
        verify_manifest(original, patched, "test.owner", TARGET)
        for report in (
            patched.replace("0x00000002", "0x00000000"),
            patched.replace("false", "true"),
            patched.replace("external", TARGET),
            patched.replace(TARGET + ".files", "test.owner.files"),
        ):
            with self.subTest(report=report), self.assertRaisesRegex(ValueError, "manifest"):
                verify_manifest(original, report, "test.owner", TARGET)

    def test_global_provider(self):
        """Require the conflicting authority to move without changing the provider class."""
        authority = "com.facebook.app.FacebookContentProvider435293627219396"
        original = (
            'A: android:name(0x01010003)="com.facebook.FacebookContentProvider"\n'
            f'A: android:authorities(0x01010018)="{authority}"'
        )
        patched = original.replace(authority, "local.pwrd.pwm.FacebookContentProvider")
        verify_manifest(original, patched, "com.pwrd.pwm", "local.pwrd.pwm")
        for bad in (original, patched.replace("com.facebook.", "local.pwrd.pwm.")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "manifest"):
                verify_manifest(original, bad, "com.pwrd.pwm", "local.pwrd.pwm")

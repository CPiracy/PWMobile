package app.template.patches.lab

import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceXml

@Suppress("unused")
val openDialogs = patch(
    name = "Open offline dialogs",
    description = "Launch the built-in exercises of the offline practice app.",
) {
    compatibleWith(
        Compatibility(
            name = "Offline practice",
            packageName = "lab.pwm.dialog",
            apkFileType = ApkFileType.APK,
            targets = listOf(AppTarget(version = "1.0")),
        )
    )
    execute {
        resourceXml("AndroidManifest.xml").use { manifest ->
            check(manifest.root.attribute("package") in setOf("lab.pwm.dialog", "lab.pwm.practice"))
            val launcher = manifest.elements("activity").single()
            check(launcher.attribute("android:name") in setOf(".Intro", "lab.pwm.dialog.Intro"))
            launcher.setAttribute("android:name", "lab.pwm.dialog.Lab")
        }
    }
}

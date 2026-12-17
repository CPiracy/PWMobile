package app.template.patches.lab

import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceXml

@Suppress("unused")
val worldEntry = patch(
    name = "Local HTTPS lesson",
    description = "Start the isolated server lesson before the resource loader.",
) {
    compatibleWith(Compatibility(
        name = "Perfect World",
        packageName = "com.pwrd.pwm",
        apkFileType = ApkFileType.APK,
        targets = listOf(AppTarget(version = "1.799.0")),
    ))
    execute {
        resourceXml("AndroidManifest.xml").use { xml ->
            val app = xml.elements("application").single()
            val unity = app.children("activity").single {
                it.attribute("android:name") == "com.wanmei.pwim.UnityPlayerActivity"
            }
            val main = unity.children("intent-filter").single { filter ->
                filter.children("action").any { it.attribute("android:name") == "android.intent.action.MAIN" }
            }
            val start = app.appendCopy(unity)
            start.removeChildren()
            start.setAttribute("android:name", "lab.pwm.dialog.Start")
            start.appendCopy(main)
            main.remove()
            unity.setAttribute("android:exported", "false")
        }
    }
}
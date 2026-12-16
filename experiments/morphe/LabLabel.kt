package app.template.patches.lab

import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceXml

private fun target(name: String, id: String, version: String) = Compatibility(
    name = name,
    packageName = id,
    apkFileType = ApkFileType.APK,
    targets = listOf(AppTarget(version = version)),
)

@Suppress("unused")
val labLabel = patch(
    name = "Lab label",
    description = "Set a localized launcher label for the local exercise.",
) {
    compatibleWith(
        target("Offline practice", "lab.pwm.dialog", "1.0"),
        target("Perfect World", "com.pwrd.pwm", "1.799.0"),
    )
    execute {
        for ((folder, label) in mapOf("values" to "PWM Lab", "values-ru" to "PWM Лаб")) {
            resourceXml("res/$folder/strings.xml").use { strings ->
                check(strings.elementByAttributeOrNull("name", "pwm_lab_label") == null)
                strings.root.appendChild("string") {
                    setAttribute("name", "pwm_lab_label")
                    text = label
                }
            }
        }
        resourceXml("AndroidManifest.xml").use { manifest ->
            manifest.elements("application").single().setAttribute("android:label", "@string/pwm_lab_label")
        }
    }
}

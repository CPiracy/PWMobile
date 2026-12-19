package app.template.patches.lab

import app.morphe.patcher.Fingerprint
import app.morphe.patcher.extensions.InstructionExtensions.addInstructions
import app.morphe.patcher.extensions.InstructionExtensions.removeInstructions
import app.morphe.patcher.patch.resourcePatch
import com.android.tools.smali.dexlib2.Opcode
import com.android.tools.smali.dexlib2.iface.instruction.ReferenceInstruction
import com.android.tools.smali.dexlib2.iface.reference.MethodReference
import org.w3c.dom.Element
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.bytecodePatch

private object AdvertisingLibraryAvailable : Fingerprint(
    definingClass = "Lcom/wpsdk/global/ad/AdvertiseManager;",
    name = "d",
    parameters = listOf("I"),
    returnType = "Z",
)

private object DeviceAnalyticsStartup : Fingerprint(
    definingClass = "Lcom/wpsdk/dfga/sdk/DfgaPlatform;",
    name = "initAppInfo",
    returnType = "V",
)

private object DeviceAnalyticsLifecycle : Fingerprint(
    definingClass = "Lcom/wpsdk/dfga/sdk/DfgaPlatform;",
    name = "setApplication",
    parameters = listOf("Landroid/app/Application;"),
    returnType = "V",
)

private const val CRASHLYTICS = "Lcom/google/firebase/crashlytics/FirebaseCrashlytics;"

private val disableCrashReports = resourcePatch {
    dependsOn(disableGoogleAnalytics)
    execute {
        document("AndroidManifest.xml").use { document ->
            val metadata = document.getElementsByTagName("meta-data")
            for (index in metadata.length - 1 downTo 0) {
                val node = metadata.item(index) as Element
                val name = node.getAttribute("android:name")
                if (name.startsWith("com.google.firebase.components:com.google.firebase.crashlytics.")) {
                    node.parentNode.removeChild(node)
                }
            }
        }
    }
}

/** Suppresses optional advertising and device analytics without skipping SDK application setup. */
@Suppress("unused")
val disableWpsdkTelemetryInit = bytecodePatch(
    name = "Disable advertising and telemetry startup",
    description = "Disable WPSDK advertising integrations, device analytics and notification components.",
) {
    compatibleWith(
        Compatibility(
            name = "Perfect World",
            packageName = "com.pwrd.pwm",
            apkFileType = ApkFileType.APK,
            targets = listOf(AppTarget(version = "1.799.0")),
        )
    )
    dependsOn(disableCrashReports)
    execute {
        AdvertisingLibraryAvailable.method.addInstructions(0, "const/4 v0, 0x0\nreturn v0")
        DeviceAnalyticsStartup.method.addInstructions(0, "return-void")
        DeviceAnalyticsLifecycle.method.addInstructions(0, "return-void")
        val writers = mapOf(
            "Lcom/wpsdk/global/base/utils/o;" to "log",
            "Lcom/wpsdk/global/core/application/GlobalSdk;" to "setCustomKey",
        )
        for ((owner, operation) in writers) {
            var removed = 0
            for (method in mutableClassDefBy(owner).methods) {
                val code = method.implementation?.instructions?.toList() ?: continue
                fun calls(index: Int, name: String): Boolean {
                    val ref = (code[index] as? ReferenceInstruction)?.reference as? MethodReference
                    return ref?.definingClass == CRASHLYTICS && ref.name == name
                }
                for (i in code.indices.reversed()) {
                    if (!calls(i, "getInstance")) continue
                    val end = i + if (operation == "log") 2 else 4
                    check(code[i + 1].opcode == Opcode.MOVE_RESULT_OBJECT)
                    check((i + 2 until end).all { code[it].opcode == Opcode.CONST_STRING })
                    check(calls(end, operation))
                    method.removeInstructions(i, end - i + 1)
                    removed++
                }
            }
            check(removed == if (operation == "log") 6 else 1) { "Unexpected Crashlytics calls in $owner" }
        }
    }
}

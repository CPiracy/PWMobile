package app.template.patches.lab

import app.morphe.patcher.Fingerprint
import app.morphe.patcher.extensions.InstructionExtensions.addInstructions
import app.morphe.patcher.patch.bytecodePatch
import app.morphe.patcher.patch.resourcePatch
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import com.android.tools.smali.dexlib2.AccessFlags
import org.w3c.dom.Element

// "Do not initialize" isolation: instead of hooking every telemetry/ads/push
// method, stop the SDK init entry points so the modules never start.
// See research/morphe-wpsdk.md: UnityPlayerApplication.onCreate -> GlobalSdk.init
// (early AppsFlyer/AdvertiseManager, DFGA, Firebase Crashlytics) is separate from
// SDKService.initSDK; ContentProvider.onCreate runs even before Application.
// Caveat: late FirebaseCrashlytics.getInstance()/log calls must stay safe — keep
// the collection-off manifest flags (DisableGoogleAnalyticsPatch) so getInstance
// works but sends nothing, rather than removing the class outright.

private val initProviders = listOf(
    "com.google.firebase.provider.FirebaseInitProvider",
    "com.facebook.internal.FacebookInitProvider",
    "com.adjust.sdk.SystemLifecycleContentProvider",
    "com.appsflyer.xiaomi_referrer.XiaomiReferrerInitProvider",
    "com.appsflyer.huawei_referrer.HuaweiReferrerInitProvider",
    "com.appsflyer.samsung_referrer.SamsungReferrerInitProvider",
    "com.vk.api.sdk.internal.VKInitProvider",
    "com.wpsdk.log.InitPersistentLogProvider",
    "com.huawei.agconnect.core.provider.AGConnectInitializeProvider",
)

private val pushAndRecord = listOf(
    "com.wpsdk.global.core.moudle.push.FMPushService",
    "com.wpsdk.global.core.moudle.record.RoleLoginRecordReceiver",
    "com.google.android.gms.measurement.AppMeasurementJobService",
    "com.google.android.gms.measurement.AppMeasurementReceiver",
    "com.google.android.gms.measurement.AppMeasurementService",
)

private val pwmCompatibility = Compatibility(
    name = "Perfect World",
    packageName = "com.pwrd.pwm",
    apkFileType = ApkFileType.APK,
    targets = listOf(AppTarget(version = "1.799.0")),
)

private val disableTelemetryComponents = resourcePatch(
    name = "Disable telemetry/ads/push components (manifest)",
    description = "Disables SDK init providers, push service, login-record receiver and AppMeasurement components.",
) {
    compatibleWith(pwmCompatibility)
    execute {
        document("AndroidManifest.xml").use { document ->
            val application = document.getElementsByTagName("application").item(0) as? Element
                ?: error("AndroidManifest.xml has no <application>")
            val targets = (initProviders + pushAndRecord).toSet()
            for (tag in listOf("provider", "service", "receiver")) {
                val nodes = application.getElementsByTagName(tag)
                for (i in 0 until nodes.length) {
                    val node = nodes.item(i) as? Element ?: continue
                    if (node.getAttribute("android:name") in targets) {
                        node.setAttribute("android:enabled", "false")
                    }
                }
            }
        }
    }
}

object GlobalSdkInitFingerprint : Fingerprint(
    definingClass = "Lcom/wpsdk/global/core/application/GlobalSdk;",
    name = "init",
    accessFlags = listOf(AccessFlags.PUBLIC, AccessFlags.STATIC),
    returnType = "V",
)

@Suppress("unused")
val disableWpsdkTelemetryInit = bytecodePatch(
    name = "Do not initialize WPSDK telemetry/ads/push",
    description = "No-ops GlobalSdk.init (early AppsFlyer/DFGA/Crashlytics) and disables init providers/push/record " +
        "components. Complements the auth bridge and Google-analytics manifest opt-out; game RecordEvent telemetry " +
        "is separate.",
) {
    compatibleWith(pwmCompatibility)
    dependsOn(disableTelemetryComponents)

    execute {
        GlobalSdkInitFingerprint.method.addInstructions(0, "return-void")
    }
}

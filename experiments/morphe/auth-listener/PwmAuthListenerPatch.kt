package app.template.patches.lab

import app.morphe.patcher.Fingerprint
import app.morphe.patcher.extensions.InstructionExtensions.addInstructions
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import com.android.tools.smali.dexlib2.AccessFlags

private const val SDK = "Llab/pwm/auth/SDKServiceOverride;"
private const val PH = "Llab/pwm/auth/PlatformHelperOverride;"
private const val LISTENER = "Llab/pwm/auth/listener/SDKServiceOverride;"

private fun target(name: String, id: String, version: String) = Compatibility(
    name = name,
    packageName = id,
    apkFileType = ApkFileType.APK,
    targets = listOf(AppTarget(version = version)),
)

// Variant 2: trigger redirects plus initSDK. No jniCall hook is needed:
// the stock dispatcher routes doLogin/doLogout to the redirected
// SDKService methods, and the bridge starts inside initSDK.
object SDKServiceDoLoginFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/SDKService;",
    name = "doLogin",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "V",
)

object SDKServiceDoLogoutFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/SDKService;",
    name = "doLogout",
    accessFlags = listOf(AccessFlags.PRIVATE),
    returnType = "V",
)

object SDKServiceEnterUserCenterFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/SDKService;",
    name = "enterUserCenter",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "V",
)

// initSDK carries only the WPSDK wiring (three callbacks + initSdk call),
// so a whole-method replacement loses no local setup from init().
object SDKServiceInitSDKFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/SDKService;",
    name = "initSDK",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "V",
    parameters = emptyList(),
)

object PlatformHelperGetCDNUrlListFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "getCDNUrlList",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

object PlatformHelperGetCDNIPFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "getCDNIP",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

object PlatformHelperIsEnableUpdateFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "isEnableUpdate",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

object PlatformHelperGetDeviceUDIDFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "getDeviceUDID",
    accessFlags = listOf(AccessFlags.PRIVATE),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

@Suppress("unused")
val pwmAuthListener = patch(
    name = "Pwm auth bridge (stock listeners)",
    description = "Redirect WPSDK auth triggers and hand the stock login/logout callbacks to the lab bridge.",
) {
    compatibleWith(
        target("Perfect World", "com.pwrd.pwm", "1.799.0"),
        target("Offline practice", "lab.pwm.dialog", "1.0"),
    )

    extendWith("extensions/extension.mpe")

    execute {
        SDKServiceDoLoginFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->doLogin()V
                return-void
            """
        )

        SDKServiceDoLogoutFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->doLogout()V
                return-void
            """
        )

        SDKServiceEnterUserCenterFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->enterUserCenter()V
                return-void
            """
        )

        // Stock $3/$4 go to the bridge; WPSDK receives inert mocks.
        SDKServiceInitSDKFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $LISTENER->initSDK()V
                return-void
            """
        )

        PlatformHelperGetCDNUrlListFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $PH->cdnUrlList()Ljava/lang/String;
                move-result-object v0
                return-object v0
            """
        )

        PlatformHelperGetCDNIPFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $PH->cdnIp()Ljava/lang/String;
                move-result-object v0
                return-object v0
            """
        )

        PlatformHelperIsEnableUpdateFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $PH->isEnableUpdate()Ljava/lang/String;
                move-result-object v0
                return-object v0
            """
        )

        PlatformHelperGetDeviceUDIDFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $PH->deviceUDID()Ljava/lang/String;
                move-result-object v0
                return-object v0
            """
        )
    }
}

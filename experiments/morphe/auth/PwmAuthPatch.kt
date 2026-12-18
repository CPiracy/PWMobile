package app.template.patches.lab

import app.morphe.patcher.Fingerprint
import app.morphe.patcher.InstructionLocation
import app.morphe.patcher.extensions.InstructionExtensions.addInstructions
import app.morphe.patcher.methodCall
import app.morphe.patcher.patch.ApkFileType
import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import com.android.tools.smali.dexlib2.AccessFlags

private const val SDK = "Llab/pwm/auth/SDKServiceOverride;"
private const val PH = "Llab/pwm/auth/PlatformHelperOverride;"

private fun target(name: String, id: String, version: String) = Compatibility(
    name = name,
    packageName = id,
    apkFileType = ApkFileType.APK,
    targets = listOf(AppTarget(version = version)),
)

// Whole-method redirects for the auth entry points (SDKService).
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

// The stock Unity->Java dispatcher: PlatformHelper.jniCall(func, json) -> String.
// The stock body stays (Log.d audit + per-func dispatch); the hook is appended
// right after the leading Log.d so it runs on every jniCall without changing
// the dispatcher's behaviour.
object PlatformHelperJniCallFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "jniCall",
    accessFlags = listOf(AccessFlags.PUBLIC, AccessFlags.STATIC),
    returnType = "Ljava/lang/String;",
    parameters = listOf("Ljava/lang/String;", "Ljava/lang/String;"),
    filters = listOf(
        // First instruction group of the stock body: Log.d("SDK", "----jniCall ...").
        // The hook goes right after the Log.d call.
        methodCall(
            definingClass = "Landroid/util/Log;",
            name = "d",
            location = InstructionLocation.MatchAfterLast(),
        ),
    ),
)

// CDN address getters: full redirect so the game downloads from the
// server-delivered address instead of the resources.arsc default.
// Before sign-in they return an invalid domain (fail fast, no local mirror).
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

// isEnableUpdate: redirect to skip the CDN resource update stage.
// The stock method reads from resources.arsc; we return "0" (false) so
// Unity proceeds to the login forms without waiting for CDN.
object PlatformHelperIsEnableUpdateFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "isEnableUpdate",
    accessFlags = listOf(AccessFlags.PUBLIC),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

// getDeviceUDID: the stock body reads WPSDK getDFUniqueIDs(activity)["udid"],
// which is null without a live WPSDK session. Unity puts the value into the
// required CG_LOGIN.bimac field, so a null aborts the game login packet.
object PlatformHelperGetDeviceUDIDFingerprint : Fingerprint(
    definingClass = "Lcom/wm/shh/zx/PlatformHelper;",
    name = "getDeviceUDID",
    accessFlags = listOf(AccessFlags.PRIVATE),
    returnType = "Ljava/lang/String;",
    parameters = emptyList(),
)

@Suppress("unused")
val pwmAuth = patch(
    name = "Pwm auth bridge",
    description = "Replace WPSDK auth entry points with the local HTTPS bridge.",
) {
    compatibleWith(
        target("Perfect World", "com.pwrd.pwm", "1.799.0"),
        target("Offline practice", "lab.pwm.dialog", "1.0"),
    )

    extendWith("extensions/extension.mpe")

    execute {
        // doLogin() -> SDKServiceOverride.doLogin()
        SDKServiceDoLoginFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->doLogin()V
                return-void
            """
        )

        // doLogout() -> SDKServiceOverride.doLogout()
        SDKServiceDoLogoutFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->doLogout()V
                return-void
            """
        )

        // enterUserCenter() -> SDKServiceOverride.enterUserCenter()
        SDKServiceEnterUserCenterFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $SDK->enterUserCenter()V
                return-void
            """
        )

        // PlatformHelper.jniCall keeps its stock body; the hook runs right
        // after the leading Log.d. Static method with ins=2: v2=func, v3=paramJson.
        PlatformHelperJniCallFingerprint.method.addInstructions(
            PlatformHelperJniCallFingerprint.instructionMatches.last().index + 1,
            """
                invoke-static {v2, v3}, $PH->onJniCall(Ljava/lang/String;Ljava/lang/String;)V
            """
        )

        // CDN address: full redirect to the bridge.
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

        // isEnableUpdate: redirect to the adapter. Returns "0" before login
        // (skip CDN) and "1" after login (allow CDN update check).
        PlatformHelperIsEnableUpdateFingerprint.method.addInstructions(
            0,
            """
                invoke-static {}, $PH->isEnableUpdate()Ljava/lang/String;
                move-result-object v0
                return-object v0
            """
        )

        // getDeviceUDID: stable lab identifier instead of the dead WPSDK map.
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

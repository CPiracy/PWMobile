package lab.pwm.auth;

import android.app.Activity;
import java.lang.reflect.Field;

/**
 * Adapter that intercepts the Global 252 SDK entry points and delegates to
 * {@link Bridge} without hard-coding the transport.
 *
 * <p>Whole-method redirects (inserted at position 0):
 * <ul>
 *   <li>{@code SDKService.doLogin()} — {@code ()V} PUBLIC</li>
 *   <li>{@code SDKService.doLogout()} — {@code ()V} PRIVATE</li>
 *   <li>{@code SDKService.enterUserCenter()} — {@code ()V} PUBLIC</li>
 *   <li>{@code PlatformHelper.getCDNUrlList()} — {@code ()String} PUBLIC</li>
 *   <li>{@code PlatformHelper.getCDNIP()} — {@code ()String} PUBLIC</li>
 * </ul>
 *
 * <p>Tail hook (appended after the stock leading {@code Log.d}):
 * <ul>
 *   <li>{@code PlatformHelper.jniCall(String, String)} — the stock dispatcher
 *       keeps running; the hook lazily initializes the bridge from the stock
 *       {@code SDKService.unity3DActivity} field on the first call.</li>
 * </ul>
 *
 * <p>{@code SDKService.init(Activity)} is NOT patched: appending code after
 * its stock body breaks D8 verification (the last register holds a
 * {@code Display}, not the {@code Activity} parameter).
 */
public final class SdkAuthAdapter {

    private static volatile boolean bridgeReady;

    private SdkAuthAdapter() {}

    /**
     * Lazily initializes the bridge from the stock activity.
     *
     * <p>Called from the first {@code jniCall} / CDN getter, after the
     * stock {@code init()} has stored the activity in the private static
     * {@code SDKService.unity3DActivity} field.
     */
    private static void ensureBridge() {
        if (bridgeReady) return;
        try {
            Field field = com.wm.shh.zx.SDKService.class.getDeclaredField("unity3DActivity");
            field.setAccessible(true);
            Object activity = field.get(null);
            if (activity instanceof Activity) {
                Bridge.init((Activity) activity);
                bridgeReady = true;
                android.util.Log.i("PwmAuth", "Bridge initialized (lazy), pre-login");
                // Lab flow: authenticate now, but hold onLogin so Unity
                // shows its login forms before the callback lands.
                Bridge.login();
                return;
            }
        } catch (Exception e) {
            android.util.Log.w("PwmAuth", "ensureBridge failed", e);
        }
    }

    /**
     * Hooks the stock {@code PlatformHelper.jniCall} dispatcher after the
     * leading {@code Log.d}.
     *
     * <p>Lazily initializes the bridge. The stock dispatcher still handles
     * the function; the hook re-routes the auth entry points to the bridge
     * (the stock {@code doLogin}/WPSDK UI path is dead for the lab build).
     *
     * @param func the function name requested from Unity
     * @param paramJson the parameters for the function
     */
    public static void onJniCall(String func, String paramJson) {
        if (!bridgeReady) {
            ensureBridge();
        }
        android.util.Log.i("PwmAuth", "onJniCall: " + func + " bridgeReady=" + bridgeReady);
        if (bridgeReady && func != null) {
            switch (func) {
                case "doLogin":
                case "login":
                    triggerLogin();
                    break;
                case "doLogout":
                case "logout":
                    Bridge.logout();
                    break;
                case "enterUserCenter":
                    Bridge.userCenter();
                    break;
                case "isEnableUpdate":
                    // Return "0" to skip the CDN resource update stage.
                    // The stock dispatcher will still run, but the Unity C#
                    // side reads the jniCall return value, not the hook.
                    // This only logs; the actual override is via the
                    // PlatformHelper.isEnableUpdate redirect (added in
                    // PwmAuthPatch.kt).
                    break;
                default:
                    break;
            }
        }
    }

    private static volatile boolean loginCompleted = false;

    /**
     * Whether the CDN resource update stage is enabled.
     *
     * <p>Returns {@code "0"} until the login flow completes and Unity has
     * processed the {@code onLogin} callback. After that returns {@code "1"}
     * so the game can check for resource updates from the server-delivered CDN.
     *
     * @return {@code "0"} before login is complete, {@code "1"} after
     */
    public static String isEnableUpdate() {
        ensureBridge();
        String result = loginCompleted ? "1" : "0";
        android.util.Log.i("PwmAuth", "isEnableUpdate -> " + result + " (loginCompleted=" + loginCompleted + ")");
        return result;
    }

    /**
     * Marks the login as complete, enabling the CDN update stage.
     * Called from the {@code onLogin} callback path.
     */
    static void markLoginCompleted() {
        loginCompleted = true;
        android.util.Log.i("PwmAuth", "markLoginCompleted");
    }

    /**
     * CDN address for the game downloader.
     *
     * <p>Matches {@code PlatformHelper.getCDNUrlList()} — {@code ()String}.
     * Before sign-in returns the invalid domain so downloads fail fast
     * (no local mirror); after sign-in returns the server-delivered value.
     */
    public static String cdnUrlList() {
        ensureBridge();
        String result = Bridge.cdnUrlList();
        android.util.Log.i("PwmAuth", "cdnUrlList -> " + result);
        return result;
    }

    /**
     * Triggers the lab sign-in.
     *
     * <p>Called from the {@code triggerLogin} jniCall branch when Unity
     * requests the (stock) login flow. Runs the hardcoded-credentials
     * login on the bridge's background executor.
     */
    public static void triggerLogin() {
        ensureBridge();
        android.util.Log.i("PwmAuth", "triggerLogin called");
        Bridge.login();
        Bridge.releaseOnLogin();
    }

    /**
     * Stable device identifier for the game login packet.
     *
     * <p>Matches {@code PlatformHelper.getDeviceUDID()} — {@code ()String}.
     * The stock body reads the WPSDK unique-id map, which is null without
     * a live WPSDK session; Unity requires the value in {@code CG_LOGIN.bimac},
     * so the lab returns a fixed non-null identifier instead.
     *
     * @return a constant lab device identifier
     */
    public static String deviceUDID() {
        return "lab-udid-000000000001";
    }

    /**
     * CDN IP override for the game downloader.
     *
     * <p>Matches {@code PlatformHelper.getCDNIP()} — {@code ()String}.
     * The lab server is addressed by name, so the stock empty value is kept
     * (no IP pinning) both before and after sign-in.
     */
    public static String cdnIp() {
        return "";
    }

    /**
     * Delegates sign-in to the bridge.
     * Matches {@code SDKService.doLogin()} — {@code ()V}.
     */
    public static void doLogin() {
        triggerLogin();
    }

    /**
     * Delegates sign-out to the bridge.
     * Matches {@code SDKService.doLogout()} — {@code ()V}.
     */
    public static void doLogout() {
        ensureBridge();
        Bridge.logout();
    }

    /**
     * Opens the account cabinet.
     * Matches {@code SDKService.enterUserCenter()} — {@code ()V}.
     */
    public static void enterUserCenter() {
        ensureBridge();
        Bridge.userCenter();
    }
}

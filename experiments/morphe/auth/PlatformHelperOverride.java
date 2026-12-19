package lab.pwm.auth;

/**
 * Overrides of the Global 252 {@code PlatformHelper} getters and dispatcher.
 *
 * <p>Whole-method redirects (inserted at position 0):
 * <ul>
 *   <li>{@code getCDNUrlList()} — {@code ()String} PUBLIC</li>
 *   <li>{@code getCDNIP()} — {@code ()String} PUBLIC</li>
 *   <li>{@code isEnableUpdate()} — {@code ()String} PUBLIC</li>
 *   <li>{@code getDeviceUDID()} — {@code ()String} PRIVATE</li>
 * </ul>
 *
 * <p>Tail hook (appended after the stock leading {@code Log.d}), direct
 * variant only: {@code jniCall(String, String)} keeps the stock dispatcher
 * and re-routes the auth entry points to the bridge.
 */
public final class PlatformHelperOverride {

    private PlatformHelperOverride() {}

    /**
     * Hooks the stock {@code PlatformHelper.jniCall} dispatcher.
     *
     * <p>Starts the bridge lazily and re-routes the auth functions; the
     * stock dispatcher still handles every function afterwards.
     *
     * @param func the function name requested from Unity
     * @param paramJson the parameters for the function
     */
    public static void onJniCall(String func, String paramJson) {
        if ("enterUserCenter".equals(func)) {
            Bridge.userCenter();
            return;
        }
        Bridge.ensureStarted();
        android.util.Log.i("PwmAuth", "onJniCall: " + func + " bridgeReady=" + Bridge.isReady());
        if (Bridge.isReady() && func != null) {
            switch (func) {
                case "doLogin":
                case "login":
                    SDKServiceOverride.triggerLogin();
                    break;
                case "doLogout":
                case "logout":
                    Bridge.logout();
                    break;
                default:
                    break;
            }
        }
    }

    /** Returns "1" only while the current server has supplied a valid CDN URL. */
    public static String isEnableUpdate() {
        Bridge.ensureStarted();
        String result = Bridge.INVALID_CDN.equals(Bridge.cdnUrlList()) ? "0" : "1";
        android.util.Log.i("PwmAuth", "isEnableUpdate -> " + result);
        return result;
    }

    /**
     * CDN address for the game downloader.
     *
     * <p>Matches {@code PlatformHelper.getCDNUrlList()} — {@code ()String}.
     * Before sign-in returns the invalid domain so downloads fail fast
     * (no local mirror); after sign-in returns the server-delivered value.
     *
     * @return the CDN address, or the invalid domain before sign-in
     */
    public static String cdnUrlList() {
        Bridge.ensureStarted();
        String result = Bridge.cdnUrlList();
        android.util.Log.i("PwmAuth", "cdnUrlList -> " + result);
        return result;
    }

    /**
     * CDN IP override for the game downloader.
     *
     * <p>Matches {@code PlatformHelper.getCDNIP()} — {@code ()String}.
     * The lab server is addressed by name, so the stock empty value is kept
     * (no IP pinning) both before and after sign-in.
     *
     * @return an empty string (no IP pinning)
     */
    public static String cdnIp() {
        return "";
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
}

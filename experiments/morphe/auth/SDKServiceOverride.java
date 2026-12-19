package lab.pwm.auth;

/**
 * Overrides of the Global 252 {@code SDKService} auth entry points.
 *
 * <p>Whole-method redirects (inserted at position 0) delegate to
 * {@link Bridge} without hard-coding the transport:
 * <ul>
 *   <li>{@code SDKService.doLogin()} — {@code ()V} PUBLIC</li>
 *   <li>{@code SDKService.doLogout()} — {@code ()V} PRIVATE</li>
 *   <li>{@code SDKService.enterUserCenter()} — {@code ()V} PUBLIC</li>
 * </ul>
 *
 * <p>The listener variant additionally overrides {@code SDKService.initSDK()}
 * in {@code lab.pwm.auth.listener.SDKServiceOverride}.
 */
public final class SDKServiceOverride {

    private SDKServiceOverride() {}

    /**
     * Triggers the lab sign-in and releases a held {@code onLogin}.
     *
     * <p>Reached both from the redirected {@code doLogin} and from the
     * {@code jniCall} hook of the direct variant.
     */
    public static void triggerLogin() {
        Bridge.ensureStarted();
        android.util.Log.i("PwmAuth", "triggerLogin called");
        if (Bridge.isAuthCompleted()) {
            Bridge.reissue();
        } else {
            Bridge.login();
        }
        Bridge.releaseOnLogin();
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
        Bridge.ensureStarted();
        Bridge.logout();
    }

    /**
     * Opens the lab account window (own form per the ticket, not WPSDK).
     * Matches {@code SDKService.enterUserCenter()} — {@code ()V}.
     */
    public static void enterUserCenter() {
        Bridge.ensureStarted();
        Bridge.userCenter();
    }
}

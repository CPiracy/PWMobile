package lab.pwm.auth.listener;

import android.app.Activity;
import android.util.Log;
import com.wm.shh.zx.SDKService;
import com.wm.shh.zx.SDKService$3;
import com.wm.shh.zx.SDKService$4;
import com.wpsdk.global.core.GlobalSDKGamePlatform;
import com.wpsdk.global.core.IGlobalSdkAPICallback.IInitCallback;
import com.wpsdk.global.core.IGlobalSdkAPICallback.ILoginCallback;
import com.wpsdk.global.core.IGlobalSdkAPICallback.ILogoutCallback;
import lab.pwm.auth.Bridge;

/**
 * Variant 2 of the auth adapter: the stock login/logout callbacks are handed
 * to this module instead of WPSDK, and WPSDK receives inert mocks.
 *
 * <p>The patched {@code SDKService.initSDK()} delegates here. The stock
 * {@code SDKService$3.onLoginSuccess} already builds {@code uid + "\t" + token}
 * and sends {@code AndroidHelper.onLogin} without touching its outer instance,
 * so the callbacks are constructed with a null outer and reused as the
 * delivery path: no Unity message format is reimplemented and no WPSDK
 * interface behavior is overridden.
 */
public final class SDKServiceOverride {

    private static final String TAG = "PwmAuthListener";

    private SDKServiceOverride() {}

    /**
     * Replaces the stock {@code initSDK} body: binds the stock callbacks to
     * the bridge and initializes WPSDK with inert mock callbacks.
     */
    public static void initSDK() {
        Activity activity = SDKService.unity3DActivity;
        ILoginCallback login = new SDKService$3(null);
        ILogoutCallback logout = new SDKService$4(null);
        Bridge.setDelivery(new Bridge.Delivery() {
            @Override public void login(String userId, String token) {
                login.onLoginSuccess(userId, token, "local");
            }
            @Override public void fail(int code, String message) {
                login.onLoginFail(code, message, null);
            }
            @Override public void logout() {
                logout.onLogoutSuccess("succeed");
            }
        });
        // Bridge is up before WPSDK wiring: init() stored the activity already,
        // and initSdk may block on the publisher config fetch.
        Bridge.init(activity);
        Bridge.login();
        GlobalSDKGamePlatform.getInstance()
                .initSdk(activity, new MockInit(), new MockLogin(), new MockLogout());
        Log.i(TAG, "initSDK: stock callbacks bound to bridge, WPSDK got mocks");
    }
    /** Inert init callback: the stock one only writes a log line. */
    static final class MockInit implements IInitCallback {
        @Override public void finish() {}
    }

    /** Inert login callback: WPSDK login branches stay dead in the lab. */
    static final class MockLogin implements ILoginCallback {
        @Override public void onDisagreePrivacy() {}
        @Override public void onLoginCancel() {}
        @Override public void onLoginFail(int code, String message, String detail) {}
        @Override public void onLoginSuccess(String userId, String token, String method) {}
    }

    /** Inert logout callback. */
    static final class MockLogout implements ILogoutCallback {
        @Override public void onLogoutFail(int code, String message) {}
        @Override public void onLogoutSuccess(String value) {}
    }
}

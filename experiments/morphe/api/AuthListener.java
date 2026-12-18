package lab.pwm.dialog;

/** Asynchronous account results. Class names refer to the Global 252 Android build. */
public interface AuthListener {
    /**
     * Reports successful sign-in.
     * Matches {@code com.wm.shh.zx.SDKService$3.onLoginSuccess(String, String, String)}.
     */
    void onLoginSuccess(String userId, String token, String loginMethod);

    /**
     * Reports a sign-in error. The last argument is provider-specific.
     * Matches {@code com.wm.shh.zx.SDKService$3.onLoginFail(int, String, String)}.
     */
    void onLoginFail(int code, String message, String detail);

    /** Reports cancellation. Matches {@code com.wm.shh.zx.SDKService$3.onLoginCancel()}. */
    void onLoginCancel();

    /** Reports successful sign-out. Matches {@code com.wm.shh.zx.SDKService$4.onLogoutSuccess(String)}. */
    void onLogoutSuccess(String value);

    /** Reports a sign-out error. Matches {@code com.wm.shh.zx.SDKService$4.onLogoutFail(int, String)}. */
    void onLogoutFail(int code, String message);
}

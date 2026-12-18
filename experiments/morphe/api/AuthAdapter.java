package lab.pwm.dialog;

import java.util.Objects;

/** Delegates the Global 252 account commands to the local app. */
public final class AuthAdapter {
    private final Runnable login;
    private final Runnable logout;
    private final Runnable userCenter;

    public AuthAdapter(Runnable login, Runnable logout, Runnable userCenter) {
        this.login = Objects.requireNonNull(login);
        this.logout = Objects.requireNonNull(logout);
        this.userCenter = Objects.requireNonNull(userCenter);
    }

    /** Requests sign-in. Matches {@code com.wm.shh.zx.SDKService.doLogin()}. */
    public void doLogin() {
        login.run();
    }

    /** Requests sign-out. Matches {@code com.wm.shh.zx.SDKService.doLogout()}. */
    public void doLogout() {
        logout.run();
    }

    /** Opens the account screen. Matches {@code com.wm.shh.zx.SDKService.enterUserCenter()}. */
    public void enterUserCenter() {
        userCenter.run();
    }
}

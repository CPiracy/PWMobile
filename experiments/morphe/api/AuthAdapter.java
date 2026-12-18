package lab.pwm.dialog;

import java.util.Objects;
import java.util.function.Consumer;

/** Delegates account commands and result notifications to the local app. */
public final class AuthAdapter {
    private final Runnable login;
    private final Runnable logout;
    private final Runnable userCenter;
    private final Consumer<String> loginResult;
    private final Consumer<String> logoutResult;

    public AuthAdapter(Runnable login, Runnable logout, Runnable userCenter,
                       Consumer<String> loginResult, Consumer<String> logoutResult) {
        this.login = Objects.requireNonNull(login);
        this.logout = Objects.requireNonNull(logout);
        this.userCenter = Objects.requireNonNull(userCenter);
        this.loginResult = Objects.requireNonNull(loginResult);
        this.logoutResult = Objects.requireNonNull(logoutResult);
    }

    public void doLogin() {
        login.run();
    }

    public void doLogout() {
        logout.run();
    }

    public void enterUserCenter() {
        userCenter.run();
    }

    public void onLogin(String value) {
        onLoginCallback(value);
    }

    public void onLoginCallback(String value) {
        loginResult.accept(value);
    }

    public void onLogout(String value) {
        onLogoutCallback(value);
    }

    public void onLogoutCallback(String value) {
        logoutResult.accept(value);
    }
}

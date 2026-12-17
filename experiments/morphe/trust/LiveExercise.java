package lab.pwm.dialog;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.widget.TextView;
import java.util.Locale;

import lab.pwm.trust.LabTransport;

import static android.content.DialogInterface.*;
import static lab.pwm.dialog.Lab.Screen.*;
import static lab.pwm.dialog.R.string.*;

/** Connect the actual dialog buttons to a disposable server from the instrumentation thread. */
public class LiveExercise extends Instrumentation {
    Lab lab;
    LabTransport api;
    private Lab.Screen request;
    private boolean reject;
    private boolean seen;
    private int checks;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    final void check(boolean passed, String label) {
        if (!passed) throw new AssertionError(label + " during " + lab.screen);
        checks++;
    }

    final void stage(Lab.Screen screen, int message) {
        waitForIdleSync();
        check(lab.screen == screen && lab.current.isShowing(), "screen");
        check(lab.error == message, "message");
        if (message != 0) {
            int index = screen == SERVER ? 0 : screen == CODE ? 2 : 1;
            check(((TextView) lab.fields.getChildAt(index)).getText().toString().equals(lab.ui.getString(message)),
                    "localized error");
        }
    }

    private void click() throws Exception {
        request = null;
        runOnMainSync(() -> lab.current.getButton(BUTTON_POSITIVE).performClick());
        waitForIdleSync();
        check(request == lab.screen, "active button");
        switch (request) {
            case SERVER:
                String name = api.discover();
                if (name == null) {
                    String digest = api.fingerprint();
                    runOnMainSync(() -> {
                        lab.scenario = lab.trustedRoot != null ? changed : seen ? returned : first;
                        lab.presented = digest;
                        lab.show(TRUST, lab.scenario == changed ? changed : 0);
                    });
                } else openLogin(name);
                break;
            case TRUST:
                String confirmed = api.confirm();
                lab.trustedRoot = lab.presented;
                openLogin(confirmed);
                break;
            case LOGIN:
                String loginResult = api.submit("/session", reject);
                if (loginResult.equals("bad_login")) runOnMainSync(() -> lab.show(LOGIN, bad_login));
                else if (loginResult.equals("code")) runOnMainSync(() -> lab.show(CODE, 0));
                else throw new AssertionError(loginResult);
                break;
            case CODE:
                String codeResult = api.submit("/session/totp", reject);
                if (codeResult.equals("bad_code")) runOnMainSync(() -> lab.show(CODE, bad_code));
                else if (codeResult.equals("done")) runOnMainSync(() -> lab.show(DONE, 0));
                else throw new AssertionError(codeResult);
                break;
            default:
                throw new AssertionError("Unexpected action");
        }
    }

    private void openLogin(String name) {
        check(name.equals("Offline Lab"), "verified server name");
        seen = true;
        runOnMainSync(() -> lab.show(LOGIN, 0));
    }

    final void inspect(int index, String fingerprint) {
        runOnMainSync(() -> lab.fields.getChildAt(index).performClick());
        waitForIdleSync();
        TextView digest = lab.details.findViewById(android.R.id.text1);
        check(digest.getText().toString().equals(Lab.formatted(fingerprint)), "visible SHA-256");
        runOnMainSync(() -> lab.details.dismiss());
    }

    void runFlow(Locale locale) throws Exception {
        seen = false;
        runOnMainSync(() -> {
            lab.menu(locale);
            lab.start(first);
            lab.host = api.address();
            lab.onAction = screen -> request = screen;
            lab.show(SERVER, 0);
        });
        stage(SERVER, 0);
        click();
        stage(TRUST, 0);
        String oldRoot = api.fingerprint();
        inspect(1, oldRoot);
        click();
        stage(LOGIN, 0);
        reject = true;
        click();
        stage(LOGIN, bad_login);
        reject = false;
        click();
        stage(CODE, 0);
        reject = true;
        click();
        stage(CODE, bad_code);
        reject = false;
        click();
        stage(DONE, 0);

        runOnMainSync(() -> lab.show(SERVER, 0));
        click();
        stage(LOGIN, 0);
        api.rotate();
        runOnMainSync(() -> lab.show(SERVER, 0));
        click();
        stage(TRUST, changed);
        String newRoot = api.fingerprint();
        check(!newRoot.equals(oldRoot), "rotation");
        inspect(2, oldRoot);
        inspect(3, newRoot);
        runOnMainSync(() -> lab.current.getButton(BUTTON_NEGATIVE).performClick());
        stage(SERVER, 0);
        api.cancel();
        check(!api.hasCandidate(), "cancel clears pending trust");
        check(oldRoot.equals(lab.trustedRoot), "cancel preserves trust");
        click();
        stage(TRUST, changed);
        click();
        stage(LOGIN, 0);
        check(newRoot.equals(lab.trustedRoot), "confirmed rotation");

        String name = api.switchToFixtureC();
        lab.trustedRoot = null;
        openLogin(name);
        stage(LOGIN, 0);
        api.rotate();
        runOnMainSync(() -> lab.show(SERVER, 0));
        click();
        stage(TRUST, 0);
        check(lab.fields.getChildCount() == 3 && lab.trustedRoot == null, "no previous fingerprint");
        var titles = new java.util.ArrayList<android.view.View>();
        lab.current.getWindow().getDecorView().findViewsWithText(
                titles, lab.ui.getString(again), android.view.View.FIND_VIEWS_WITH_TEXT);
        check(!titles.isEmpty(), "ask again on a known origin");
        inspect(1, newRoot);
        click();
        stage(LOGIN, 0);
        check(newRoot.equals(lab.trustedRoot), "confirmed after fixture C");
    }

    LabTransport transport(Locale locale, int index) throws Exception {
        return new LabTransport(getTargetContext().getAssets());
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try {
            var context = getTargetContext();
            lab = (Lab) startActivitySync(new Intent(context, Lab.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            for (Locale locale : new Locale[]{new Locale("ru"), Locale.ENGLISH}) {
                try (LabTransport local = transport(locale, 0)) {
                    api = local;
                    runFlow(locale);
                }
            }
            output.putInt("pid", android.os.Process.myPid());
            output.putString("result", "PASS " + checks + " dialog checks over loopback HTTPS, RU + EN");
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, output);
        }
    }
}

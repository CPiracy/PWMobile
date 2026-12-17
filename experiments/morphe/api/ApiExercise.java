package lab.pwm.dialog;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import android.widget.CheckBox;
import android.widget.TextView;
import java.net.ConnectException;
import java.nio.file.Files;
import java.util.Arrays;
import javax.crypto.AEADBadTagException;

import static android.content.DialogInterface.BUTTON_POSITIVE;
import static lab.pwm.dialog.Lab.Screen.*;
import static lab.pwm.dialog.R.string.*;

/** Connect the patched lesson's existing buttons to a real local HTTPS fixture. */
public final class ApiExercise extends Instrumentation {
    private final LessonApi api = new LessonApi();
    private Lab lab;
    private Lab.Screen request;
    private boolean wrongRoot;
    private boolean totp;
    private boolean outage;
    private String phase = "launch";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        String mode = args.getString("mode", "");
        wrongRoot = mode.equals("wrong-root");
        if (!wrongRoot && !mode.equals("plain") && !mode.equals("totp")) throw new IllegalArgumentException("Bad mode");
        totp = mode.equals("totp");
        outage = "yes".equals(args.getString("outage"));
        start();
    }

    private void show(Lab.Screen screen, int message) {
        runOnMainSync(() -> lab.show(screen, message));
        waitForIdleSync();
        if (!lab.current.isShowing() || lab.screen != screen || lab.error != message) throw new AssertionError();
        if (message != 0) {
            TextView row = (TextView) lab.fields.getChildAt(screen == SERVER ? 0 : screen == CODE ? 2 : 1);
            if (!row.getText().toString().equals(lab.ui.getString(message))) throw new AssertionError();
        }
    }

    private void tap(Lab.Screen expected) {
        request = null;
        runOnMainSync(() -> lab.current.getButton(BUTTON_POSITIVE).performClick());
        waitForIdleSync();
        if (request != expected) throw new AssertionError();
    }

    private void signIn() throws Exception {
        phase = "server";
        runOnMainSync(() -> {
            lab.host = LessonApi.ADDRESS;
            lab.onAction = screen -> request = screen;
        });
        show(SERVER, 0);
        tap(SERVER);
        String display = api.serverName() + " · " + LessonApi.ADDRESS;
        runOnMainSync(() -> lab.host = display);
        show(LOGIN, 0);
        runOnMainSync(() -> ((CheckBox) lab.fields.getChildAt(3)).performClick());
        if (!lab.rememberSignIn || !((TextView) lab.fields.getChildAt(0)).getText().toString().equals(display)) {
            throw new AssertionError();
        }
        phase = "invalid login";
        tap(LOGIN);
        api.login(true, true);
        if (api.signedIn()) throw new AssertionError();
        show(LOGIN, bad_login);
        phase = "login";
        tap(LOGIN);
        if (api.login(true, false) != totp) throw new AssertionError();
        if (totp) {
            phase = "invalid code";
            if (api.signedIn()) throw new AssertionError();
            show(CODE, 0);
            tap(CODE);
            api.code(LessonApi.Sample.INVALID);
            if (api.signedIn()) throw new AssertionError();
            show(CODE, bad_code);
            phase = "code";
            tap(CODE);
            api.code(LessonApi.Sample.FIRST);
        }
        if (!api.signedIn()) throw new AssertionError();
        show(DONE, 0);
    }

    private void waitForRoute(boolean online) throws Exception {
        Bundle signal = new Bundle();
        signal.putString("route", online ? "restore" : "remove");
        sendStatus(2, signal);
        long limit = SystemClock.elapsedRealtime() + 20000;
        while (SystemClock.elapsedRealtime() < limit) {
            SystemClock.sleep(300);
            try {
                api.serverName();
                if (online) return;
            } catch (ConnectException refused) {
                if (!online) return;
            }
        }
        throw new AssertionError("Route did not change");
    }

    private void interruptRoute() throws Exception {
        phase = "offline";
        waitForRoute(false);
        try {
            if (!api.resume(api.renewal())) throw new AssertionError();
            throw new AssertionError("Expected connection refusal");
        } catch (ConnectException refused) {
            if (!api.signedIn()) throw new AssertionError();
            runOnMainSync(() -> lab.host = LessonApi.ADDRESS);
            show(SERVER, offline);
        }
        phase = "reconnect";
        waitForRoute(true);
        tap(SERVER);
        api.serverName();
    }

    private void checkStorage() throws Exception {
        phase = "encrypted storage";
        var context = getTargetContext();
        var probe = java.io.File.createTempFile("probe", ".gcm", context.getNoBackupFilesDir());
        var vault = new Renewal(context, probe);
        try {
            String sample = "public exercise marker";
            vault.save(sample);
            byte[] first = Files.readAllBytes(probe.toPath());
            vault.save(sample);
            byte[] second = Files.readAllBytes(probe.toPath());
            if (Arrays.equals(first, second) || !sample.equals(vault.read())) throw new AssertionError();
            second[second.length - 1] ^= 1;
            Files.write(probe.toPath(), second);
            try {
                vault.read();
                throw new AssertionError("Corruption accepted");
            } catch (AEADBadTagException expected) {
                vault.clear();
                if (vault.read() != null) throw new AssertionError();
            }
        } finally {
            vault.clear();
        }
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try {
            var context = getTargetContext();
            if (!context.getPackageName().equals("lab.pwm.practice")) throw new AssertionError("Patch required");
            Intent launcher = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
            if (launcher == null || !launcher.getComponent().getClassName().equals(Lab.class.getName())) {
                throw new AssertionError("Wrong launcher");
            }
            ((ApiApp) context.getApplicationContext()).manualExercise = true;
            lab = (Lab) startActivitySync(launcher);
            waitForIdleSync();
            if (wrongRoot) {
                phase = "server";
                try {
                    api.serverName();
                    throw new AssertionError("Unexpected trust");
                } catch (javax.net.ssl.SSLHandshakeException expected) {
                    output.putString("result", "PASS wrong-root");
                    finish(-1, output);
                    return;
                }
            }
            checkStorage();
            signIn();
            if (outage) interruptRoute();
            phase = "refresh";
            if (!api.resume(api.renewal())) throw new AssertionError();
            phase = "ticket";
            api.ticket();
            show(DONE, 0);
            phase = "logout";
            api.logout();
            if (api.signedIn()) throw new AssertionError();
            show(LOGIN, 0);
            output.putString("result", "PASS " + (totp ? "totp" : "plain") + (outage ? " offline" : ""));
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("failure", phase + " " + failure.getClass().getSimpleName());
            finish(1, output);
        }
    }
}

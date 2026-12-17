package lab.pwm.dialog;

import android.view.View;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Locale;
import javax.net.ssl.SSLPeerUnverifiedException;
import lab.pwm.trust.LabTransport;

import static android.content.DialogInterface.*;
import static lab.pwm.dialog.Lab.Screen.*;
import static lab.pwm.dialog.R.string.*;

/** Exercise Android's declarative CA policy and separate private bindings for two loopback ports. */
public final class PolicyExercise extends LiveExercise {
    private Lab.Screen request;

    private void press(Lab.Screen expected) {
        request = null;
        runOnMainSync(() -> lab.current.getButton(BUTTON_POSITIVE).performClick());
        waitForIdleSync();
        check(request == expected, "active button");
    }

    private void connect(LabTransport origin, int status) throws Exception {
        runOnMainSync(() -> {
            lab.host = origin.address();
            lab.show(SERVER, 0);
        });
        stage(SERVER, 0);
        press(SERVER);
        int start = origin.exchangeCount();
        String name;
        try {
            name = origin.discoverWithPolicy(status);
        } catch (IOException failure) {
            int message = failure instanceof SSLPeerUnverifiedException ? bad_name : missing;
            runOnMainSync(() -> lab.show(SERVER, message));
            throw failure;
        }
        String previous = origin.acceptedFingerprint();
        if (name != null) {
            check("Offline Lab".equals(name), "name");
            check(origin.exchangeCount() - start == (previous == null ? 1 : 2), "policy or private retry");
            runOnMainSync(() -> lab.show(LOGIN, 0));
        } else {
            String digest = origin.fingerprint();
            runOnMainSync(() -> {
                lab.trustedRoot = previous;
                lab.scenario = previous != null ? changed : origin.seen() ? returned : first;
                lab.presented = digest;
                lab.show(TRUST, lab.scenario == changed ? changed : 0);
            });
        }
    }

    private String approve(LabTransport origin, int scenario) throws Exception {
        stage(TRUST, 0);
        check(lab.scenario == scenario, "trust state");
        String digest = origin.fingerprint();
        inspect(1, digest);
        press(TRUST);
        check("Offline Lab".equals(origin.confirm()), "confirmed server");
        check(digest.equals(origin.acceptedFingerprint()), "confirmed binding");
        runOnMainSync(() -> lab.show(LOGIN, 0));
        stage(LOGIN, 0);
        return digest;
    }

    private void rejected(String fixture, int status, String previous, int attempts) throws Exception {
        api.present(fixture);
        int start = api.exchangeCount();
        try {
            connect(api, status);
            throw new AssertionError("Unexpected success " + fixture);
        } catch (IOException failure) {
            if (fixture.equals("systemMismatch")) check(failure instanceof SSLPeerUnverifiedException, "SAN");
            else check((status == 200 ? "Invalid discovery response" : "HTTP " + status)
                    .equals(failure.getMessage()), "unexpected failure");
        }
        check(api.exchangeCount() == start + attempts && !api.hasCandidate(), "unexpected retry");
        check(previous.equals(api.acceptedFingerprint()), "preserved private binding");
        stage(SERVER, fixture.equals("systemMismatch") ? bad_name : missing);
    }

    @Override void runFlow(Locale locale) throws Exception {
        runOnMainSync(() -> {
            lab.menu(locale);
            lab.start(first);
            lab.onAction = screen -> request = screen;
        });
        try (LabTransport other = new LabTransport(getTargetContext().getAssets())) {
            check(!api.address().equals(other.address()), "different ports");
            other.present("systemTest");
            connect(other, 200);
            stage(LOGIN, 0);
            other.rotate();
            connect(other, 200);
            String second = approve(other, returned);

            connect(api, 200);
            String initial = approve(api, first);
            check(!initial.equals(second), "distinct roots");
            rejected("systemTest", 302, initial, 1);
            rejected("systemTest", 503, initial, 1);
            rejected("missingName", 200, initial, 1);
            rejected("systemMismatch", 200, initial, 1);
            rejected("first", 503, initial, 2);
            api.present("renewed");
            connect(api, 200);
            stage(LOGIN, 0);
            check(initial.equals(api.acceptedFingerprint()), "private renewal");

            for (String fixture : new String[]{"systemTest", "systemRenewed"}) {
                api.present(fixture);
                connect(api, 200);
                stage(LOGIN, 0);
                check(api.acceptedFingerprint() == null && api.seen(), "policy accepted");
                connect(other, 200);
                stage(LOGIN, 0);
                check(second.equals(other.acceptedFingerprint()), "other binding survives");
            }
            api.present("first");
            connect(api, 200);
            stage(TRUST, 0);
            check(lab.fields.getChildCount() == 3 && lab.trustedRoot == null, "no old fingerprint");
            var titles = new ArrayList<View>();
            lab.current.getWindow().getDecorView().findViewsWithText(
                    titles, lab.ui.getString(again), View.FIND_VIEWS_WITH_TEXT);
            check(!titles.isEmpty(), "known address title");
            runOnMainSync(() -> lab.current.getButton(BUTTON_NEGATIVE).performClick());
            api.cancel();
            stage(SERVER, 0);
            check(!api.hasCandidate() && api.acceptedFingerprint() == null, "cancel after return");
            connect(api, 200);
            check(initial.equals(approve(api, returned)), "confirmed after policy");
        }
    }
}

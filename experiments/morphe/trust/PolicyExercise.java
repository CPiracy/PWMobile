package lab.pwm.dialog;

import android.os.Bundle;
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
    private String phase;

    @Override public void onCreate(Bundle args) {
        phase = args == null ? null : args.getString("phase");
        super.onCreate(args);
    }

    @Override LabTransport transport(Locale locale, int index) throws Exception {
        if (phase == null) return super.transport(locale, index);
        int port = (locale.equals(Locale.ENGLISH) ? 18643 : 18641) + index;
        var context = getTargetContext();
        return new LabTransport(context.getAssets(), context.getNoBackupFilesDir(), port);
    }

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
        check(java.util.Objects.equals(previous, api.acceptedFingerprint()), "preserved private binding");
        stage(SERVER, fixture.equals("systemMismatch") ? bad_name : missing);
    }

    private void decline() throws Exception {
        runOnMainSync(() -> lab.current.getButton(BUTTON_NEGATIVE).performClick());
        api.cancel();
        stage(SERVER, 0);
        check(!api.hasCandidate() && api.acceptedFingerprint() == null, "cancel without binding");
    }

    private void resume(LabTransport origin) throws Exception {
        String stored = origin.acceptedFingerprint();
        check(origin.seen() && stored != null, "restored private binding");
        connect(origin, 200);
        stage(LOGIN, 0);
        check(stored.equals(origin.acceptedFingerprint()), "same private root");
    }

    /** Each phase starts in a fresh Android process and inspects state before the next request. */
    private void restartFlow(LabTransport other) throws Exception {
        other.rotate();
        if (phase.equals("cancel") || phase.equals("enroll")) {
            check(!api.seen() && !other.seen(), "no history");
            connect(api, 200);
            if (phase.equals("cancel")) {
                stage(TRUST, 0);
                decline();
                rejected("systemTest", 503, null, 1);
                check(!api.seen(), "no visit after cancel or error");
            } else {
                String initial = approve(api, first);
                connect(other, 200);
                check(!initial.equals(approve(other, first)), "different origins");
            }
            return;
        }

        resume(other);
        switch (phase) {
            case "reject":
                resume(api);
                rejected("systemTest", 302, api.acceptedFingerprint(), 1);
                rejected("missingName", 200, api.acceptedFingerprint(), 1);
                break;
            case "policy":
                resume(api);
                api.present("systemTest");
                connect(api, 200);
                stage(LOGIN, 0);
                check(api.seen() && api.acceptedFingerprint() == null, "policy replaced root");
                break;
            case "return":
                check(api.seen() && api.acceptedFingerprint() == null, "only history restored");
                connect(api, 200);
                stage(TRUST, 0);
                check(lab.scenario == returned && lab.fields.getChildCount() == 3, "ask again");
                decline();
                break;
            case "confirm":
                check(api.seen() && api.acceptedFingerprint() == null, "cancel kept history");
                connect(api, 200);
                approve(api, returned);
                break;
            case "reopen":
                resume(api);
                break;
            default:
                throw new IllegalArgumentException("Unknown lesson phase");
        }
    }

    @Override void runFlow(Locale locale) throws Exception {
        runOnMainSync(() -> {
            lab.menu(locale);
            lab.start(first);
            lab.onAction = screen -> request = screen;
        });
        try (LabTransport other = transport(locale, 1)) {
            if (phase != null) {
                restartFlow(other);
                return;
            }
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
            decline();
            connect(api, 200);
            check(initial.equals(approve(api, returned)), "confirmed after policy");
        }
    }
}

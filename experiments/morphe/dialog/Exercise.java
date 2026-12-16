package lab.pwm.dialog;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.CheckBox;
import android.widget.TextView;
import java.util.Locale;

import static android.content.DialogInterface.*;
import static lab.pwm.dialog.Lab.Screen.*;
import static lab.pwm.dialog.R.string.*;

/** Device tests that exercise the dialogs without external services. */
public final class Exercise extends Instrumentation {
    private Lab lab;
    private int checks;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    private void check(boolean value, String test) {
        if (!value) throw new AssertionError(test + " during " + lab.screen + " in " + lab.scenario);
        checks++;
    }

    private void stage(Lab.Screen expected, int error) {
        check(lab.screen == expected && lab.current.isShowing(), "screen");
        check(lab.error == error, "error state");
        if (error != 0) {
            int position = expected == SERVER ? 0 : expected == CODE ? 2 : 1;
            TextView actual = (TextView) lab.fields.getChildAt(position);
            check(actual.getText().toString().equals(lab.ui.getString(error)), "message");
            check(actual.getGravity() == android.view.Gravity.CENTER, "centering");
        }
        for (int i = 0; i < lab.fields.getChildCount(); i++)
            check(!(lab.fields.getChildAt(i) instanceof android.widget.EditText), "no input");
    }

    private void click(int id) {
        runOnMainSync(() -> lab.current.getButton(id).performClick());
        waitForIdleSync();
    }

    private void begin(int scenario) {
        runOnMainSync(() -> lab.start(scenario));
        waitForIdleSync();
        stage(SERVER, scenario == old_error ? timeout : 0);
        click(BUTTON_POSITIVE);
    }

    private void verify(Locale locale) {
        runOnMainSync(() -> lab.menu(locale));
        check(lab.ui.getString(server).equals(locale == Locale.ENGLISH ? "Select server" : "Выбор сервера"), "locale");
        int label = lab.getApplicationInfo().labelRes;
        check(label != 0 && lab.ui.getString(label).equals(locale == Locale.ENGLISH ? "Offline practice" : "Учебный режим"),
                "localized launcher label");
        check(lab.getApplicationInfo().icon != 0
                && lab.getApplicationInfo().loadIcon(lab.getPackageManager()) != null, "launcher icon");
        for (int id : new int[]{first, changed, returned}) {
            begin(id);
            stage(TRUST, id == changed ? changed : 0);
            check(lab.host.contains(":8443") == (id != first), "optional port");
            check(lab.fields.getChildCount() == (id == changed ? 5 : 3), "fingerprint count");
            TextView guidance = (TextView) lab.fields.getChildAt(lab.fields.getChildCount() - 1);
            check(guidance.getText().toString().equals(lab.ui.getString(compare)), "verification guidance");
            check(lab.current.getButton(BUTTON_NEGATIVE).getText().toString().equals(lab.ui.getString(back)), "back");
            check(lab.current.getButton(BUTTON_POSITIVE).getText().toString().equals(lab.ui.getString(
                    id == first ? trust : trust_again)), "trust");
            int start = id == changed ? 2 : 1;
            for (int row = start; row <= (id == changed ? 3 : 1); row++) {
                View field = lab.fields.getChildAt(row);
                runOnMainSync(field::performClick);
                waitForIdleSync();
                check(lab.details.isShowing(), "details");
                String hex = row == 2 ? Lab.OLD : Lab.NEW;
                TextView digest = lab.details.findViewById(android.R.id.text1);
                check(digest.getLineCount() == 4, "four visible lines");
                String[] lines = digest.getText().toString().split("\n");
                check(lines.length == 4 && hex.length() == 64, "digest size");
                for (String line : lines) check(line.length() == 23, "eight bytes");
                check(digest.getText().toString().replace(" ", "").replace("\n", "").equals(hex), "digest integrity");
                runOnMainSync(() -> lab.details.getButton(BUTTON_NEGATIVE).performClick());
                waitForIdleSync();
            }
            click(BUTTON_NEGATIVE);
            stage(SERVER, 0);
            check(id == changed ? Lab.OLD.equals(lab.trustedRoot) : lab.trustedRoot == null,
                    "cancellation leaves the previous root intact");
            click(BUTTON_POSITIVE);
            click(BUTTON_POSITIVE);
            stage(LOGIN, 0);
            check(Lab.NEW.equals(lab.trustedRoot), "acceptance");
            click(BUTTON_NEGATIVE);
            stage(SERVER, 0);
            click(BUTTON_POSITIVE);
            stage(LOGIN, 0);
        }
        for (int id : new int[]{offline, timeout, missing, invalid, bad_name, expired_ca}) {
            begin(id);
            stage(SERVER, id);
            check(lab.current.getButton(BUTTON_POSITIVE).getText().toString().equals(lab.ui.getString(connect)), "retry");
            click(BUTTON_POSITIVE);
            if (id == invalid || id == bad_name || id == expired_ca) stage(SERVER, id);
            else stage(LOGIN, 0);
        }
        for (int id : new int[]{known, system, expired}) {
            begin(id);
            stage(LOGIN, 0);
            check(lab.fields.getChildAt(3) instanceof CheckBox, "sign-in option");
            click(BUTTON_POSITIVE);
            stage(CODE, 0);
            click(BUTTON_NEGATIVE);
            stage(LOGIN, 0);
        }
        begin(known);
        runOnMainSync(() -> lab.fields.getChildAt(3).performClick());
        check(lab.rememberSignIn && !lab.rememberHost, "independent remember choices");
        click(BUTTON_NEGATIVE);
        runOnMainSync(() -> lab.fields.getChildAt(1).performClick());
        check(lab.rememberSignIn && lab.rememberHost, "remember server");
        click(BUTTON_POSITIVE);
        stage(LOGIN, 0);
        check(((CheckBox) lab.fields.getChildAt(3)).isChecked(), "selection survived back");
        begin(login_offline);
        click(BUTTON_POSITIVE);
        stage(LOGIN, offline);
        click(BUTTON_POSITIVE);
        stage(CODE, 0);
        begin(code_offline);
        click(BUTTON_POSITIVE);
        click(BUTTON_POSITIVE);
        stage(CODE, offline);
        click(BUTTON_POSITIVE);
        stage(DONE, 0);
        begin(expired_code);
        click(BUTTON_POSITIVE);
        click(BUTTON_POSITIVE);
        stage(LOGIN, expired_code);
        click(BUTTON_POSITIVE);
        stage(CODE, 0);
        begin(no_totp);
        click(BUTTON_POSITIVE);
        stage(DONE, 0);
        begin(saved);
        stage(DONE, 0);
        begin(old_error);
        stage(DONE, 0);
        check(lab.rememberHost && lab.rememberSignIn && Lab.NEW.equals(lab.trustedRoot), "retained state");
        begin(bad_login);
        click(BUTTON_POSITIVE);
        stage(LOGIN, bad_login);
        click(BUTTON_POSITIVE);
        stage(CODE, 0);
        begin(bad_code);
        click(BUTTON_POSITIVE);
        click(BUTTON_POSITIVE);
        stage(CODE, bad_code);
        click(BUTTON_POSITIVE);
        stage(DONE, 0);
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try {
            var context = getTargetContext();
            Intent entry = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
            if (entry == null || !entry.getComponent().getClassName().equals(Lab.class.getName())) {
                throw new AssertionError("The launcher must resolve to the patched dialog activity");
            }
            lab = (Lab) startActivitySync(entry);
            waitForIdleSync();
            stage(SERVER, 0);
            click(BUTTON_POSITIVE);
            stage(TRUST, 0);
            click(BUTTON_POSITIVE);
            stage(LOGIN, 0);
            click(BUTTON_POSITIVE);
            stage(CODE, 0);
            click(BUTTON_POSITIVE);
            stage(DONE, 0);
            click(BUTTON_POSITIVE);
            verify(new Locale("ru"));
            verify(Locale.ENGLISH);
            output.putString("result", "PASS " + checks + " checks, 20 scenarios x 2 languages");
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, output);
        }
    }
}

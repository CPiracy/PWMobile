package lab.pwm.dialog;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.Locale;

import static lab.pwm.dialog.R.string.*;

/** Offline demonstration with fixed labels and no text input. */
public final class Lab extends Activity {
    /** Optional entry point supplied only by the loopback exercise. */
    interface Entry {
        boolean open(Lab activity);
    }

    Runnable onBack;
    Runnable onFinish;
    enum Screen { SERVER, TRUST, LOGIN, CODE, DONE }
    String host;
    static final String OLD = "71AC45EDF2C14FD026AB03A89D935FBB5E64BD0F56CAA06E1F7B1F7E5F4C9DAC";
    static final String NEW = "EB40B01677611C82F3E2A55080376701FD613BA0F930DA174157B329F1441315";
    Context ui;
    AlertDialog current;
    AlertDialog details;
    LinearLayout fields;
    Screen screen;
    int scenario;
    int error;
    boolean rememberHost;
    boolean rememberSignIn;
    String trustedRoot;
    String presented = NEW;
    java.util.function.Consumer<Screen> onAction;
    boolean failed;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (getApplication() instanceof Entry entry && entry.open(this)) return;
        menu(Locale.getDefault());
        start(first);
    }

    /** Choose the language of this preview independently of system settings. */
    void menu(Locale language) {
        Configuration config = new Configuration(getResources().getConfiguration());
        config.setLocale(language);
        ui = createConfigurationContext(config);
        ScrollView scroll = new ScrollView(this);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(list);
        for (String value : new String[]{"Русский", "English"}) {
            Button button = new Button(this);
            button.setText(value);
            button.setOnClickListener(v -> menu(value.equals("English") ? Locale.ENGLISH : new Locale("ru")));
            list.addView(button);
        }
        for (int id : new int[]{first, changed, returned, system, known, saved, expired, old_error, offline,
                timeout, missing, invalid, bad_name, expired_ca, bad_login, no_totp, bad_code,
                login_offline, code_offline, expired_code}) {
            Button button = new Button(this);
            button.setText(ui.getString(id));
            button.setOnClickListener(v -> start(id));
            list.addView(button);
        }
        setContentView(scroll);
    }

    /** Reset all simulated outcomes for one exercise. */
    void start(int id) {
        scenario = id;
        host = id == first ? "game.example.org" : "game.example.org:8443";
        failed = false;
        rememberHost = id == old_error || id == saved || id == expired;
        rememberSignIn = id == saved || id == old_error;
        trustedRoot = id == changed ? OLD : (id == known || id == old_error ? NEW : null);
        show(Screen.SERVER, id == old_error ? timeout : 0);
    }

    private TextView line(String value, boolean framed) {
        TextView row = new TextView(this);
        row.setText(value);
        row.setTextSize(16);
        row.setGravity(framed ? Gravity.START : Gravity.CENTER);
        if (framed) {
            row.setBackgroundResource(android.R.drawable.edit_text);
        }
        row.setPadding(12, 16, 12, 16);
        fields.addView(row);
        return row;
    }

    private void warning() {
        if (error != 0) line(ui.getString(error), false).setTextColor(Color.rgb(179, 25, 30));
    }

    private void remember(boolean address) {
        CheckBox choice = new CheckBox(this);
        choice.setText(ui.getString(address ? remember_server : remember_user));
        choice.setChecked(address ? rememberHost : rememberSignIn);
        choice.setOnCheckedChangeListener((v, checked) -> {
            if (address) rememberHost = checked;
            else rememberSignIn = checked;
        });
        fields.addView(choice);
    }

    /** Format exactly 32 synthetic bytes as four display rows. */
    static String formatted(String hex) {
        StringBuilder rows = new StringBuilder();
        for (int i = 0; i < hex.length(); i += 2) {
            if (i > 0) rows.append(i % 16 == 0 ? '\n' : ' ');
            rows.append(hex, i, i + 2);
        }
        return rows.toString();
    }

    private void fingerprint(int label, String hex) {
        android.text.SpannableStringBuilder text = new android.text.SpannableStringBuilder(ui.getString(label));
        text.setSpan(new android.text.style.ForegroundColorSpan(Color.rgb(99, 99, 99)), 0, text.length(), 0);
        text.append(" ").append(hex.substring(0, 8)).append("…").append(hex.substring(56));
        TextView field = line("", true);
        field.setTextColor(Color.BLACK);
        field.setText(text);
        field.setOnClickListener(v -> {
            TextView digest = new TextView(this);
            digest.setId(android.R.id.text1);
            digest.setBackgroundResource(android.R.drawable.edit_text);
            digest.setTypeface(Typeface.MONOSPACE);
            digest.setTextColor(Color.BLACK);
            digest.setGravity(Gravity.CENTER);
            digest.setTextSize(15);
            digest.setPadding(8, 24, 8, 24);
            digest.setText(formatted(hex));
            details = new AlertDialog.Builder(this).setTitle("SHA-256").setView(digest)
                .setPositiveButton(ui.getString(copy), (d, which) -> getSystemService(ClipboardManager.class)
                    .setPrimaryClip(ClipData.newPlainText("SHA-256", hex)))
                .setNegativeButton(ui.getString(back), null).show();
        });
    }

    /** Render one system dialog. The test runner drives the same buttons. */
    void show(Screen next, int alert) {
        if (current != null) current.dismiss();
        screen = next;
        error = alert;
        fields = new LinearLayout(this);
        fields.setOrientation(LinearLayout.VERTICAL);
        int padding = (int) (18 * getResources().getDisplayMetrics().density);
        fields.setPadding(padding, 0, padding, 0);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(fields);
        int title;
        int action;
        switch (screen) {
            case SERVER:
                title = server;
                warning();
                line(host, true);
                remember(true);
                action = connect;
                break;
            case TRUST:
                title = scenario == first ? first : again;
                line(host, false);
                warning();
                if (scenario == changed) fingerprint(old, trustedRoot);
                fingerprint(scenario == changed ? fresh : fingerprint, presented);
                line(ui.getString(compare), false);
                action = scenario == first ? trust : trust_again;
                break;
            case LOGIN:
                title = login;
                line(host, false);
                warning();
                line(ui.getString(username), true);
                line(ui.getString(password), true);
                remember(false);
                action = enter;
                break;
            case CODE:
                title = code;
                line(ui.getString(prompt), false);
                line("• • • • • •", true);
                warning();
                action = confirm;
                break;
            default:
                title = done;
                action = back;
        }
        AlertDialog.Builder dialog = new AlertDialog.Builder(this).setTitle(ui.getString(title)).setView(scroll)
            .setOnCancelListener(d -> previous())
            .setPositiveButton(ui.getString(action), (d, i) -> advance());
        if (next != Screen.DONE) dialog.setNegativeButton(ui.getString(back), (d, i) -> previous());
        current = dialog.show();
    }

    private void previous() {
        if (onBack != null) {
            onBack.run();
            return;
        }
        if (screen == Screen.CODE) show(Screen.LOGIN, 0);
        else if (screen != Screen.SERVER && screen != Screen.DONE) show(Screen.SERVER, 0);
        else current.dismiss();
    }

    private void advance() {
        if (onAction != null) {
            onAction.accept(screen);
            return;
        }
        switch (screen) {
            case SERVER:
                if (scenario == invalid || scenario == expired_ca || scenario == bad_name
                        || (error == 0 && (scenario == missing || scenario == offline || scenario == timeout))) {
                    show(Screen.SERVER, scenario);
                } else if (!NEW.equals(trustedRoot) && (scenario == changed || scenario == first || scenario == returned)) {
                    show(Screen.TRUST, scenario == changed ? changed : 0);
                } else {
                    show(rememberSignIn && (scenario == saved || scenario == old_error) ? Screen.DONE : Screen.LOGIN, 0);
                }
                break;
            case TRUST:
                trustedRoot = NEW;
                show(Screen.LOGIN, 0);
                break;
            case LOGIN:
                if (!failed && (scenario == bad_login || scenario == login_offline)) {
                    failed = true;
                    show(Screen.LOGIN, scenario == login_offline ? offline : bad_login);
                } else show(scenario == no_totp ? Screen.DONE : Screen.CODE, 0);
                break;
            case CODE:
                if (!failed && (scenario == bad_code || scenario == expired_code || scenario == code_offline)) {
                    failed = true;
                    if (scenario == expired_code) show(Screen.LOGIN, expired_code);
                    else show(Screen.CODE, scenario == code_offline ? offline : bad_code);
                } else show(Screen.DONE, 0);
                break;
            case DONE:
                current.dismiss();
        }
    }

    @Override protected void onDestroy() {
        if (onFinish != null) onFinish.run();
        if (details != null) details.dismiss();
        if (current != null) current.dismiss();
        super.onDestroy();
    }
}

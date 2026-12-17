package lab.pwm.dialog;

import static lab.pwm.dialog.Words.*;

import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Android controls for a visibly labelled, fixed-account exercise. */
final class Forms {
    private final Start activity;
    private LinearLayout fields;

    Forms(Start activity) {
        this.activity = activity;
    }

    private void begin() {
        fields = new LinearLayout(activity);
        fields.setOrientation(LinearLayout.VERTICAL);
        int margin = Math.round(16 * activity.getResources().getDisplayMetrics().density);
        fields.setPadding(margin, 8, margin, 8);
        fields.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
    }

    private TextView line(String text) {
        TextView row = new TextView(activity);
        row.setGravity(Gravity.CENTER);
        row.setTextSize(16);
        row.setText(text);
        fields.addView(row);
        return row;
    }

    private void warning(String text) {
        if (text != null) line(text).setTextColor(Color.rgb(185, 28, 28));
    }

    private EditText input(String hint, int type) {
        EditText field = new EditText(activity);
        field.setSingleLine();
        field.setInputType(type);
        field.setHint(hint);
        field.setSaveEnabled(false);
        fields.addView(field);
        return field;
    }

    private CheckBox remember(String text, boolean checked) {
        CheckBox option = new CheckBox(activity);
        option.setText(text);
        option.setChecked(checked);
        fields.addView(option);
        return option;
    }

    private void show(String title, String action, Runnable next, Runnable cancel) {
        ScrollView scroll = new ScrollView(activity);
        scroll.addView(fields);
        new AlertDialog.Builder(activity).setTitle(title).setView(scroll)
                .setPositiveButton(action, (d, i) -> next.run())
                .setNegativeButton(back, (d, i) -> cancel.run())
                .setOnCancelListener(d -> cancel.run()).show();
    }

    void serverPage(String error) {
        begin();
        line(lesson);
        warning(error);
        EditText host = input(LessonApi.ADDRESS, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        host.setText(LessonApi.ADDRESS);
        CheckBox save = remember(remember_server, activity.rememberHost);
        show(server, connect, () -> {
            activity.rememberHost = save.isChecked();
            if (LessonApi.ADDRESS.equals(host.getText().toString().trim())) activity.discover();
            else serverPage(missing);
        }, activity::finish);
    }

    private void digest(String label, String hex) {
        TextView field = line(label + "  " + hex.substring(0, 8) + "…" + hex.substring(56));
        field.setBackgroundResource(android.R.drawable.edit_text);
        field.setOnClickListener(v -> {
            TextView value = new TextView(activity);
            value.setTypeface(Typeface.MONOSPACE);
            value.setGravity(Gravity.CENTER);
            value.setTextSize(16);
            value.setText(hex.replaceAll("(.{16})(?!$)", "$1\n"));
            new AlertDialog.Builder(activity).setTitle("SHA-256").setView(value)
                    .setPositiveButton(copy, (d, i) -> activity.getSystemService(ClipboardManager.class)
                            .setPrimaryClip(ClipData.newPlainText("SHA-256", hex)))
                    .setNegativeButton(back, null).show();
        });
    }

    void approve(String previous, String candidate, Runnable accept) {
        begin();
        line(LessonApi.ADDRESS);
        if (previous != null) {
            warning(changed);
            digest(old, previous);
        }
        digest(previous == null ? fingerprint : fresh, candidate);
        line(compare);
        show(previous == null ? first : again, previous == null ? trust : trust_again, accept,
                () -> serverPage(null));
    }

    void credentials(String error) {
        begin();
        line("Offline Lab · " + LessonApi.ADDRESS);
        warning(error);
        line(lesson + " · lesson / only-a-lab-example");
        EditText account = input(username, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        EditText pass = input(password, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        CheckBox save = remember(remember_lesson, activity.rememberLogin);
        show(login, enter, () -> {
            boolean correct = "lesson".contentEquals(account.getText())
                    && "only-a-lab-example".contentEquals(pass.getText());
            pass.getText().clear();
            activity.signIn(save.isChecked(), correct);
        }, () -> serverPage(null));
    }

    void factor(String error) {
        begin();
        line(prompt);
        line(lesson + " · 287082");
        EditText pin = input(code, InputType.TYPE_CLASS_NUMBER);
        warning(error);
        show(code, confirm, () -> activity.submit("287082".contentEquals(pin.getText())), () -> credentials(null));
    }

    void roster(String names, Runnable proceed) {
        begin();
        line(lesson + " · TCP");
        line(names);
        show(role_list, play, proceed, activity::logout);
    }
}
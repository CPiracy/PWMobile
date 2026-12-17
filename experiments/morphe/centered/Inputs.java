package lab.pwm.dialog;

import android.app.Activity;
import android.graphics.Color;
import android.text.Editable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextWatcher;
import android.text.method.DigitsKeyListener;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import com.unity3d.player.UnityPlayer;

/** Native editors inside the Unity lesson frames. Input stays in the test activity. */
final class Inputs extends FrameLayout {
    private final EditText server, login, password, code;
    private int page = 0;
    private boolean single = true;
    private String action = "Подключиться";

    Inputs(Activity activity) {
        super(activity);
        setImportantForAutofill(IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        setImportantForContentCapture(IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        activity.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING);
        server = field("Адрес сервера", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        login = field("Логин", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        password = field("Пароль", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        code = field("000000", InputType.TYPE_CLASS_NUMBER);
        code.setKeyListener(DigitsKeyListener.getInstance("0123456789"));
        code.setRawInputType(InputType.TYPE_CLASS_NUMBER);
        code.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        login.setImeOptions(EditorInfo.IME_ACTION_NEXT | EditorInfo.IME_FLAG_NO_EXTRACT_UI);
        activity.addContentView(this, new LayoutParams(-1, -1));
        setOnApplyWindowInsetsListener((view, insets) -> {
            int height = insets.getInsets(WindowInsets.Type.ime()).bottom;
            activity.findViewById(android.R.id.content).setTranslationY(-height / 2f);
            return insets;
        });
        server.setVisibility(VISIBLE);
    }

    private EditText field(String hint, int type) {
        EditText input = new EditText(getContext());
        input.setSaveEnabled(false);
        input.setVisibility(GONE);
        input.setSingleLine();
        input.setInputType(type);
        input.setImeOptions(EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_EXTRACT_UI
                | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        input.setHint(hint);
        input.setBackground(null);
        input.setPadding(0, 0, 0, 0);
        input.setGravity(Gravity.CENTER);
        input.setTextColor(Color.rgb(72, 60, 75));
        input.setHintTextColor(Color.rgb(125, 117, 129));
        input.setOnEditorActionListener((view, id, event) -> {
            if (id == EditorInfo.IME_ACTION_NEXT) password.requestFocus();
            else dismissKeyboard();
            return true;
        });
        input.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable s) { updateAction(); }
        });
        addView(input, new LayoutParams(1, 1, Gravity.CENTER));
        return input;
    }

    @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
        super.onSizeChanged(w, h, oldW, oldH);
        position();
    }

    private void position() {
        float scale = getHeight() / 750f;
        if (scale == 0) return;
        EditText[] active = switch (page) {
            case 0, 1 -> new EditText[]{server};
            case 4, 5 -> new EditText[]{login, password};
            case 6, 7 -> new EditText[]{code};
            default -> new EditText[0];
        };
        for (int i = 0; i < active.length; i++) {
            EditText field = active[i];
            LayoutParams params = (LayoutParams) field.getLayoutParams();
            params.width = Math.round(InputGeometry.WIDTH * scale);
            params.height = Math.round(InputGeometry.HEIGHT * scale);
            field.setLayoutParams(params);
            field.setTranslationY(-InputGeometry.Y[page][i] * scale);
            field.setTextSize(TypedValue.COMPLEX_UNIT_PX, 19 * scale);
        }
    }

    void dismissKeyboard() {
        getContext().getSystemService(InputMethodManager.class).hideSoftInputFromWindow(getWindowToken(), 0);
        clearFocus();
    }

    boolean ready() {
        return switch (page) {
            case 0, 1 -> Rules.present(server.getText());
            case 4, 5 -> Rules.login(login.getText(), password.getText());
            case 6, 7 -> Rules.code(code.getText());
            default -> true;
        };
    }

    boolean matchesServer(String address) {
        return address.equals(server.getText().toString().trim());
    }

    boolean matchesLogin() {
        return "lesson".contentEquals(login.getText()) && "demo".contentEquals(password.getText());
    }

    boolean matchesCode() {
        return "287082".contentEquals(code.getText());
    }

    void show(int index, boolean one, String caption) {
        dismissKeyboard();
        page = index;
        single = one;
        action = caption;
        boolean credentials = page == 4 || page == 5;
        server.setVisibility(page <= 1 ? VISIBLE : GONE);
        login.setVisibility(credentials ? VISIBLE : GONE);
        password.setVisibility(credentials ? VISIBLE : GONE);
        code.setVisibility(page == 6 || page == 7 ? VISIBLE : GONE);
        if (!credentials) password.getText().clear();
        if (page != 6 && page != 7) code.getText().clear();
        position();
        updateAction();
    }

    private void updateAction() {
        boolean enabled = ready();
        String label = enabled ? "[url=pwmlocal252://connect]" + action + "[/url]"
                : "[756F79]" + action + "[-]";
        UnityPlayer.UnitySendMessage(single ? "LessonSingle" : "LessonNext", "set_text", label);
        toggle(2720, !enabled && single);
        toggle(2730, !enabled && !single);
    }

    private static void toggle(int id, boolean enabled) {
        UnityPlayer.UnitySendMessage("Lesson" + (enabled ? "On" : "Off") + id, "OnClick", "");
    }
}

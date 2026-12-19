package lab.pwm.dialog;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.graphics.Color;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextWatcher;
import android.text.method.DigitsKeyListener;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import javax.net.ssl.SSLException;

/** Demonstrates the reusable authentication session using native Android controls. */
public final class FormsActivity extends Activity {
    private static final int MUTED = Color.rgb(81, 91, 108);
    private static final int ERROR = Color.rgb(160, 35, 44);
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private AuthSession auth;
    private LinearLayout fields;
    private TextView progress;
    private Runnable back;
    private boolean busy;
    private boolean switchingServer;
    private String address = "";
    private String account = "";
    private boolean rememberServer, rememberLogin;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::navigateBack);
        auth = new AuthSession(this);
        server("");
        request(() -> {
            String saved = auth.restoreServer();
            if (saved == null) return () -> server("");
            address = saved;
            rememberServer = true;
            return render(auth.selectServer(address, true));
        }, failure -> server(error(failure)));
    }

    private Runnable render(AuthSession.Step result) {
        String warning = switch (result.notice()) {
            case NONE -> "";
            case INVALID_LOGIN -> "Неверный логин или пароль";
            case INVALID_CODE -> "Неверный одноразовый код";
            case EXPIRED_CODE -> "Время запроса на вход истекло";
            case EXPIRED_SESSION -> "Срок сохранённого входа истёк";
            case PREVIOUS_LOGOUT_FAILED -> "Новый вход выполнен. Прежняя сессия завершится на сервере по сроку действия.";
            case STORAGE_FAILED -> "Вход завершён. Не удалось обновить сохранённые данные.";
        };
        return switch (result.stage()) {
            case TRUST -> this::trust;
            case LOGIN -> () -> {
                account = auth.draftAccount();
                rememberLogin = auth.rememberLogin();
                login(warning);
            };
            case CODE -> () -> code(warning);
            case SIGNED_IN -> () -> {
                switchingServer = false;
                menu(warning);
            };
        };
    }

    private void abandon() {
        auth.cancelAttempt();
        switchingServer = false;
        if (auth.activeAccount() != null) menu("");
        else server("");
    }

    private void server(String warning) {
        page("Выбор сервера", warning, auth.activeAccount() == null ? this::finish : () -> accountPage(""));
        EditText input = edit("Адрес сервера", address, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("Адрес сервера (имя или IP:порт)");
        CheckBox remember = choice("Запомнить сервер", rememberServer);
        Button connect = primary("Подключиться", () -> {
            String origin = Rules.origin(input.getText().toString());
            address = input.getText().toString();
            rememberServer = remember.isChecked();
            if (origin == null) {
                server("Введите корректный HTTPS-адрес");
                return;
            }
            address = origin;
            request(() -> render(auth.selectServer(address, rememberServer)), failure -> server(error(failure)));
        });
        enableWhen(connect, () -> Rules.present(input.getText()), input);
        if (auth.activeAccount() != null) button("Назад", () -> accountPage(""));
    }

    private void trust() {
        AuthSession.Trust proposed = auth.proposedTrust();
        boolean changed = proposed.previousFingerprint() != null;
        page(changed ? "Снова доверять серверу?" : "Доверять этому серверу?",
                changed ? "Отпечаток сервера изменился" : "", this::declineTrust);
        line(proposed.origin());
        if (changed) {
            button("Старый отпечаток", () -> fingerprint(proposed.previousFingerprint()));
            line(shortFingerprint(proposed.previousFingerprint()));
        }
        button(changed ? "Новый отпечаток" : "Отпечаток сертификата",
                () -> fingerprint(proposed.fingerprint()));
        line(shortFingerprint(proposed.fingerprint()));
        line("Сверьте SHA-256 с администратором сервера.");
        primary(changed ? "Доверять снова" : "Доверять",
                () -> request(() -> render(auth.confirmTrust()), failure -> server(error(failure))));
        button("Не доверять", this::declineTrust);
    }

    private void declineTrust() {
        auth.declineTrust();
        server("");
    }

    private static String shortFingerprint(String hex) {
        return hex.substring(0, 8) + "…" + hex.substring(56);
    }

    private void fingerprint(String hex) {
        page("SHA-256", "", this::trust);
        for (int i = 0; i < hex.length(); i += 16) {
            TextView digest = line(hex.substring(i, i + 16).replaceAll("(..)(?!$)", "$1 "));
            digest.setTypeface(android.graphics.Typeface.MONOSPACE);
            digest.setGravity(Gravity.CENTER);
        }
        button("Копировать", () -> {
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("SHA-256", hex));
            progress.setVisibility(View.VISIBLE);
            progress.setText("Отпечаток скопирован");
        });
        button("Назад", this::trust);
    }

    private void login(String warning) {
        Runnable previous = auth.activeAccount() != null && !switchingServer ? () -> accountPage("") : () -> server("");
        page("Вход", warning, previous);
        line(auth.selectedServer().name());
        line(auth.selectedServer().origin());
        EditText user = edit("Логин", account, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        EditText password = edit("Пароль", "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        CheckBox remember = choice("Запомнить вход", rememberLogin);
        Button signIn = primary("Войти", () -> {
            account = user.getText().toString();
            String entered = password.getText().toString();
            rememberLogin = remember.isChecked();
            password.getText().clear();
            request(() -> render(auth.signIn(account, entered, rememberLogin)), failure -> login(error(failure)));
        });
        enableWhen(signIn, () -> Rules.login(user.getText(), password.getText()), user, password);
        button("Назад", previous);
    }

    private void code(String warning) {
        Runnable previous = () -> {
            auth.cancelCode();
            login("");
        };
        page("Одноразовый код", warning, previous);
        line("Введите код из приложения-аутентификатора");
        EditText input = edit("Код", "", InputType.TYPE_CLASS_NUMBER);
        input.setKeyListener(DigitsKeyListener.getInstance("0123456789"));
        input.setRawInputType(InputType.TYPE_CLASS_NUMBER);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        Button confirm = primary("Подтвердить", () -> {
            String entered = input.getText().toString();
            input.getText().clear();
            request(() -> render(auth.verifyCode(entered)), failure -> code(error(failure)));
        });
        enableWhen(confirm, () -> Rules.code(input.getText()), input);
        button("Назад", previous);
    }

    private void menu(String warning) {
        page("Вход выполнен", warning, this::finish);
        line(auth.activeAccount().server().name());
        line(auth.activeAccount().id());
        primary("Аккаунт", () -> accountPage(""));
    }

    private void accountPage(String warning) {
        auth.cancelAttempt();
        switchingServer = false;
        AuthSession.Account current = auth.activeAccount();
        address = current.server().origin();
        rememberServer = current.server().rememberServer();
        page("Аккаунт", warning, () -> menu(""));
        line(current.server().name());
        line(current.server().origin());
        line(current.id());
        button("Сменить аккаунт", () -> {
            auth.changeAccount();
            account = "";
            rememberLogin = false;
            login("");
        });
        button("Сменить сервер", () -> {
            switchingServer = true;
            server("");
        });
        button("Выйти", () -> request(() -> render(auth.signOut()), failure -> accountPage(error(failure))));
        button("Закрыть", () -> menu(""));
    }

    private void request(Callable<Runnable> action, Consumer<Throwable> failure) {
        if (busy) return;
        busy = true;
        enableTree(fields, false);
        progress.setVisibility(View.VISIBLE);
        progress.setText("Ожидание ответа…");
        worker.execute(() -> {
            Runnable result;
            try {
                result = action.call();
            } catch (Exception | AssertionError problem) {
                android.util.Log.w("PWM-Forms", problem.getClass().getSimpleName());
                result = () -> failure.accept(problem);
            }
            Runnable show = result;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                show.run();
            });
        });
    }

    private static String error(Throwable failure) {
        if (failure instanceof LessonApi.Refusal refusal) {
            if (refusal.status == 429) return "Слишком много попыток. Попробуйте позже.";
            if (refusal.status == 503) return "Сервер временно недоступен";
        }
        if (failure instanceof SSLException || failure instanceof java.security.cert.CertificateException) {
            return "Не удалось проверить сертификат сервера";
        }
        if (failure instanceof java.net.UnknownHostException) return "Сервер не найден";
        if (failure instanceof java.net.SocketTimeoutException) return "Сервер не ответил вовремя";
        if (failure instanceof java.net.SocketException) return "Не удалось подключиться к серверу";
        return "Не удалось выполнить запрос";
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void page(String title, String warning, Runnable previous) {
        back = previous;
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.rgb(245, 247, 250));
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            var bars = insets.getInsets(WindowInsets.Type.systemBars());
            int pad = dp(20);
            view.setPadding(pad + bars.left, pad + bars.top, pad + bars.right, pad + bars.bottom);
            return insets;
        });
        LinearLayout outer = new LinearLayout(this);
        outer.setGravity(Gravity.CENTER);
        outer.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(outer, new ScrollView.LayoutParams(-1, -2));
        fields = new LinearLayout(this);
        fields.setOrientation(LinearLayout.VERTICAL);
        outer.addView(fields, new LinearLayout.LayoutParams(formWidth(), -2));
        TextView heading = line(title);
        heading.setTextColor(Color.rgb(24, 32, 45));
        heading.setTextSize(25);
        heading.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        if (!warning.isEmpty()) line(warning).setTextColor(ERROR);
        progress = line("");
        progress.setTextSize(14);
        progress.setVisibility(View.GONE);
        if (auth.activeAccount() != null && !"Вход выполнен".equals(title) && !"Аккаунт".equals(title)) {
            button("Закрыть", this::abandon);
        }
        setContentView(scroll);
        int light = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        var controller = getWindow().getInsetsController();
        if (controller != null) controller.setSystemBarsAppearance(light, light);
    }

    private int formWidth() {
        return Math.min(dp(480), getResources().getDisplayMetrics().widthPixels - dp(44));
    }

    @Override public void onConfigurationChanged(android.content.res.Configuration config) {
        super.onConfigurationChanged(config);
        if (fields != null) {
            var params = fields.getLayoutParams();
            params.width = formWidth();
            fields.setLayoutParams(params);
        }
    }

    private TextView line(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(16);
        view.setTextColor(MUTED);
        view.setPadding(0, dp(4), 0, dp(4));
        fields.addView(view);
        return view;
    }

    private EditText edit(String hint, String value, int type) {
        EditText input = new EditText(this);
        input.setSingleLine();
        input.setHint(hint);
        input.setContentDescription(hint);
        input.setInputType(type);
        input.setText(value);
        input.setSaveEnabled(false);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        fields.addView(input, new LinearLayout.LayoutParams(-1, -2));
        return input;
    }

    private CheckBox choice(String label, boolean checked) {
        CheckBox box = new CheckBox(this);
        box.setText(label);
        box.setChecked(checked);
        fields.addView(box);
        return box;
    }

    private Button button(String text, Runnable action) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setOnClickListener(v -> {
            if (!busy) {
                getSystemService(android.view.inputmethod.InputMethodManager.class)
                        .hideSoftInputFromWindow(v.getWindowToken(), 0);
                action.run();
            }
        });
        fields.addView(button, new LinearLayout.LayoutParams(-1, -2));
        return button;
    }

    private Button primary(String label, Runnable action) {
        Button button = button(label, action);
        int[][] states = {{-android.R.attr.state_enabled}, {}};
        button.setBackgroundTintList(new android.content.res.ColorStateList(states,
                new int[]{Color.rgb(223, 229, 236), Color.rgb(37, 76, 125)}));
        button.setTextColor(new android.content.res.ColorStateList(states,
                new int[]{Color.rgb(107, 118, 134), Color.WHITE}));
        button.refreshDrawableState();
        return button;
    }

    private void enableWhen(Button button, BooleanSupplier valid, EditText... editors) {
        button.setEnabled(valid.getAsBoolean());
        for (EditText editor : editors) {
            editor.addTextChangedListener(new TextWatcher() {
                @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
                @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                    button.setEnabled(!busy && valid.getAsBoolean());
                }
                @Override public void afterTextChanged(Editable s) {}
            });
        }
    }

    private static void enableTree(View view, boolean enabled) {
        view.setEnabled(enabled);
        if (view instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) enableTree(group.getChildAt(i), enabled);
        }
    }

    private void navigateBack() {
        if (!busy && back != null) back.run();
    }

    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}

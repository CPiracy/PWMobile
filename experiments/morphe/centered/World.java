package lab.pwm.dialog;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import com.unity3d.player.UnityPlayer;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLHandshakeException;
import lab.pwm.trust.PeerTrust;

/** Unity front end for the isolated first-party HTTPS and TCP exercise. */
public final class World extends com.wanmei.pwim.UnityPlayerActivity {
    private static final String PREFIX = "pwmlocal252://";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private LessonApi api;
    private SharedPreferences prefs;
    private Renewal store;
    private String name;
    private boolean rememberServer, rememberLogin, wrong, busy, released;
    private int page;
    private Runnable next = this::discover;
    private Runnable back = this::finish;
    private Runnable inspect, inspectOld;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("centered-lesson", MODE_PRIVATE);
        store = new Renewal(this);
        rememberServer = prefs.getBoolean("server", false);
    }

    @Override public void startActivityForResult(Intent intent, int code, Bundle options) {
        String uri = intent.getDataString();
        if (Intent.ACTION_VIEW.equals(intent.getAction()) && uri != null && uri.startsWith(PREFIX)) {
            runOnUiThread(() -> dispatch(uri.substring(PREFIX.length())));
            return;
        }
        super.startActivityForResult(intent, code, options);
    }

    @Override public void onBackPressed() {
        if (released) super.onBackPressed();
        else dispatch("back");
    }

    private void dispatch(String action) {
        if (busy || released) return;
        switch (action) {
            case "back" -> back.run();
            case "connect" -> next.run();
            case "old" -> { if (inspectOld != null) inspectOld.run(); }
            case "new" -> { if (inspect != null) inspect.run(); }
            case "remember" -> {
                if (page <= 1) {
                    rememberServer = !rememberServer;
                    prefs.edit().putBoolean("server", rememberServer).apply();
                    home("");
                } else if (page == 4 || page == 5) {
                    rememberLogin = !rememberLogin;
                    login("");
                }
            }
            case "sample" -> {
                wrong = !wrong;
                if (page <= 1) home(wrong ? "Сервер не найден" : "");
                else if (page <= 5) login("");
                else factor("");
            }
        }
    }

    private static String link(String name, String text) {
        return "[url=" + PREFIX + name + "]" + text + "[/url]";
    }

    private static void text(String target, String value) {
        UnityPlayer.UnitySendMessage("Lesson" + target, "set_text", value);
    }

    private static void visible(int id, boolean enabled) {
        UnityPlayer.UnitySendMessage("Lesson" + (enabled ? "On" : "Off") + id, "OnClick", "");
    }

    private void display(int index, String title, String button, String cancel,
                         Runnable forward, Runnable previous, String... values) {
        page = index;
        next = forward;
        back = previous;
        inspectOld = inspect = null;
        for (int i = 0; i < 11; i++) visible(3000 + 2*i, i == page);
        int row = 0;
        for (String value : values) {
            if (!value.isEmpty()) text("G" + page + "R" + row++, value);
        }
        if (page <= 1 || page == 4 || page == 5) {
            visible(5010 + 400*page + 70*(row - 1), page <= 1 ? rememberServer : rememberLogin);
        }
        boolean single = page <= 1;
        visible(2700, !single);
        visible(1036, !single);
        visible(1037, !single);
        visible(2320, single);
        visible(2330, single);
        text("Title", title);
        text("Single", link("connect", button));
        text("Next", link("connect", button));
        text("Back", link("back", cancel));
    }

    private void home(String error) {
        display(error.isEmpty() ? 0 : 1, "Выбор сервера", "Подключиться", "",
                this::discover, this::finish, red(error),
                link("sample", wrong ? "unavailable.invalid" : LessonApi.ADDRESS),
                link("remember", "Запомнить сервер"));
    }

    private static String red(String value) {
        return value.isEmpty() ? "" : "[cc2020]" + value + "[-]";
    }

    private void request(Callable<Runnable> action) {
        busy = true;
        worker.execute(() -> {
            Runnable update;
            try {
                update = action.call();
            } catch (Exception | AssertionError failure) {
                android.util.Log.w("PWM-Lesson", failure.getClass().getSimpleName());
                update = () -> {
                    wrong = false;
                    home("Не удалось подключиться");
                };
            }
            Runnable show = update;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                show.run();
            });
        });
    }

    private void discover() {
        if (wrong) { home("Сервер не найден"); return; }
        request(() -> {
            PeerTrust observer = new PeerTrust(null);
            api = new LessonApi(observer.factory());
            String server;
            try {
                server = api.serverName();
            } catch (SSLHandshakeException failure) {
                try (var input = getAssets().open("pwm/ca.pem")) {
                    X509Certificate root = observer.verifiedRoot(failure, input);
                    String hex = HexFormat.of().withUpperCase().formatHex(
                            MessageDigest.getInstance("SHA-256").digest(root.getEncoded()));
                    String old = prefs.getString("approved", null);
                    if (hex.equals(old)) return retry(root, hex);
                    return () -> trust(old, hex, () -> request(() -> retry(root, hex)));
                }
            }
            return connected(server, null);
        });
    }

    private Runnable retry(X509Certificate root, String hex) throws Exception {
        api = new LessonApi(new PeerTrust(root).factory());
        return connected(api.serverName(), hex);
    }

    private static String brief(String hex) {
        return hex.substring(0, 8) + "…" + hex.substring(56);
    }

    private void trust(String old, String hex, Runnable accept) {
        boolean changed = old != null;
        display(changed ? 3 : 2, changed ? "Снова доверять серверу?" : "Доверять этому серверу?",
                changed ? "Доверять снова" : "Доверять", "Не доверять", accept, () -> home(""),
                changed ? red("Отпечаток сервера изменился") : LessonApi.ADDRESS,
                link("old", changed ? "Старый: " + brief(old) : "Отпечаток: " + brief(hex)),
                changed ? link("new", "Новый: " + brief(hex)) : "", "Сверьте отпечаток с администратором");
        inspect = () -> fingerprint(hex, () -> trust(old, hex, accept));
        inspectOld = changed ? () -> fingerprint(old, () -> trust(old, hex, accept)) : inspect;
    }

    private void fingerprint(String hex, Runnable close) {
        display(10, "SHA-256", "Копировать", "Назад", () -> {
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("SHA-256", hex));
            close.run();
        }, close);
        for (int i = 0; i < 4; i++) {
            text("Hex" + i, hex.substring(16*i, 16*i+16).replaceAll("(..)(?!$)", "$1 "));
        }
    }

    private Runnable connected(String server, String hex) throws Exception {
        if (!"Offline Lab".equals(server)) throw new IllegalStateException();
        name = server;
        String old = prefs.getString("approved", null);
        if (old != null && !old.equals(hex)) store.clear();
        prefs.edit().putString("approved", hex).apply();
        String previous = store.read();
        if (previous != null) {
            if (api.resume(previous)) return admitted();
            store.clear();
        }
        return () -> login("");
    }

    private void login(String error) {
        display(error.isEmpty() ? 4 : 5, "Вход", "Войти", "Назад", () -> request(() -> {
            api = api.withoutSession();
            boolean challenge = api.login(rememberLogin, wrong);
            if (wrong) return () -> login("Неверный логин или пароль");
            if (challenge) return () -> factor("");
            return admitted();
        }), () -> { wrong = false; home(""); }, error.isEmpty() ? name : red(error), link("sample","lesson"),
                link("sample",wrong ? "••••" : "••••••••"), link("remember","Запомнить вход"));
    }

    private void factor(String error) {
        display(error.isEmpty() ? 6 : 7, "Одноразовый код", "Подтвердить", "Назад", () -> request(() -> {
            api.code(wrong ? LessonApi.Sample.INVALID : LessonApi.Sample.FIRST);
            if (wrong) return () -> factor("Неверный одноразовый код");
            return admitted();
        }), () -> { wrong = false; login(""); }, "Введите код из приложения-аутентификатора",
                link("sample",wrong ? "000000" : "287082"), red(error));
    }

    private Runnable admitted() throws Exception {
        if (!api.signedIn()) throw new IllegalStateException();
        if (api.renewal() == null) store.clear();
        else store.save(api.renewal());
        try (LessonGame game = LessonGame.enter(api.ticket())) {
            var roles = game.roles();
            if (roles.size() != 2 || !"LumenFox".equals(roles.get(0).name())
                    || !"AsterOwl".equals(roles.get(1).name())) throw new IllegalStateException();
            return () -> display(9, "Вход выполнен", "Продолжить", "Выйти", () -> {
                released = true;
                UnityPlayer.UnitySendMessage("LessonGate", "OnClick", "");
            }, () -> request(() -> {
                api.logout();
                store.clear();
                return () -> home("");
            }), name, roles.get(0).name(), roles.get(1).name());
        }
    }

    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}

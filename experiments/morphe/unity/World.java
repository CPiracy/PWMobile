package lab.pwm.dialog;

import static lab.pwm.dialog.Words.*;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import com.unity3d.player.UnityPlayer;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLHandshakeException;
import lab.pwm.trust.PeerTrust;

/** Local-only exercise. Scene links select public examples and never carry account data. */
public final class World extends com.wanmei.pwim.UnityPlayerActivity {
    private static final String PREFIX = "pwmlocal252://";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private LessonApi api;
    private SharedPreferences prefs;
    private Renewal store;
    private boolean rememberLogin;
    private boolean wrong;
    private Runnable next = this::chooseServer;
    private Runnable previous = this::finish;
    private Runnable option;
    private Runnable sample;

    @Override public void onCreate(Bundle state) {
        removeTemporaryAddress();
        super.onCreate(state);
        prefs = getSharedPreferences("lesson-server", MODE_PRIVATE);
        store = new Renewal(this);
    }

    @Override public void startActivityForResult(Intent intent, int code, Bundle options) {
        String uri = intent.getDataString();
        if (Intent.ACTION_VIEW.equals(intent.getAction()) && uri != null && uri.startsWith(PREFIX)) {
            runOnUiThread(() -> dispatch(uri.substring(PREFIX.length())));
            return;
        }
        super.startActivityForResult(intent, code, options);
    }

    private void dispatch(String action) {
        if (next == null) return;
        switch (action) {
            case "back" -> previous.run();
            case "connect" -> next.run();
            case "remember" -> { if (option != null) option.run(); }
            case "sample" -> { if (sample != null) sample.run(); }
        }
    }

    private static String link(String name, String text) {
        return "[url=" + PREFIX + name + "]" + text + "[/url]";
    }

    private static void label(String name, String value) {
        UnityPlayer.UnitySendMessage("Lesson" + name, "set_text", value);
    }

    private void page(String title, String body, String button, Runnable submit, Runnable cancel, Runnable toggle) {
        sample = null;
        label("Title", title);
        label("Body", body);
        label("Next", link("connect", button));
        label("Back", link("back", cancel == null ? "Exit" : back));
        previous = cancel == null ? this::finish : cancel;
        option = toggle;
        next = submit;
    }

    private void home() {
        page(server, "", connect, this::chooseServer, null, null);
        UnityPlayer.UnitySendMessage("LessonShow", "OnClick", "");
        label("Remember", remember_server);
        label("Status", "Offline Lab");
    }

    private SharedPreferences serverOptions() {
        return getSharedPreferences(getPackageName() + ".v2.playerprefs", MODE_PRIVATE);
    }

    private void removeTemporaryAddress() {
        SharedPreferences options = serverOptions();
        if (options.getInt("LessonSaveServer", 0) == 0) {
            options.edit().remove("LessonEndpoint").apply();
        }
    }

    @Override public void onPause() {
        super.onPause();
        removeTemporaryAddress();
    }

    private void chooseServer() {
        mUnityPlayer.pause();
        mUnityPlayer.resume();
        String address = serverOptions().getString("LessonEndpoint", "");
        if (!android.net.Uri.encode(LessonApi.ADDRESS).equals(address)) {
            label("Status", "[cc2020]" + missing + "[-]");
            return;
        }
        UnityPlayer.UnitySendMessage("LessonHide", "OnClick", "");
        discover();
    }

    private void approve(String hex, Runnable accept) {
        String lines = hex.replaceAll("(.{16})(?!$)", "$1\n");
        page(first, LessonApi.ADDRESS + "\n" + link("remember", fingerprint + " " + hex.substring(0, 8)
                + "…" + hex.substring(56)) + "\n" + compare, trust, accept, this::home, () ->
                page("SHA-256", lines, copy, () -> {
                    getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("SHA-256", hex));
                    approve(hex, accept);
                }, () -> approve(hex, accept), null));
    }

    private void credentials(String error) {
        String header = "Offline Lab · " + LessonApi.ADDRESS + (error == null ? "" : "\n[cc2020]" + error + "[-]");
        String body = header + "\n" + link("sample", "[u]lesson / " + (wrong ? "invalid" : "only-a-lab-example") + "[/u]")
                + "\n" + link("remember", remember_lesson + (rememberLogin ? " (+)" : " (-)"));
        page(login, body, enter, () -> signIn(rememberLogin, !wrong), this::home, () -> {
            rememberLogin = !rememberLogin;
            credentials(null);
        });
        sample = () -> {
            wrong = !wrong;
            credentials(null);
        };
    }

    private void factor(String error) {
        String body = "Offline Lab · TOTP\n" + link("remember", wrong ? "[u]000000[/u]" : "[u]287082[/u]");
        if (error != null) body += "\n[cc2020]" + error + "[-]";
        page(code, body, confirm, () -> submit(!wrong), () -> credentials(null), () -> {
            wrong = !wrong;
            factor(null);
        });
    }

    private void discover() {
        request(() -> {
            PeerTrust observer = new PeerTrust(null);
            api = new LessonApi(observer.factory());
            String name;
            try {
                name = api.serverName();
            } catch (SSLHandshakeException failure) {
                try (var input = getAssets().open("pwm/ca.pem")) {
                    return confirmRoot(observer.verifiedRoot(failure, input));
                }
            }
            return connected(name, null);
        });
    }

    private Runnable confirmRoot(X509Certificate root) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(root.getEncoded());
        String hex = HexFormat.of().withUpperCase().formatHex(digest);
        String previous = prefs.getString("approved", null);
        if (hex.equals(previous)) return retry(root, hex);
        return () -> approve(hex, () -> request(() -> retry(root, hex)));
    }

    private Runnable retry(X509Certificate root, String hex) throws Exception {
        api = new LessonApi(new PeerTrust(root).factory());
        return connected(api.serverName(), hex);
    }

    private Runnable connected(String name, String hex) throws Exception {
        if (!"Offline Lab".equals(name)) throw new IllegalStateException();
        prefs.edit().putString("approved", hex).apply();
        String previous = store.read();
        if (previous != null) {
            if (api.resume(previous)) return authorized();
            store.clear();
        }
        wrong = false;
        return () -> credentials(null);
    }

    private void signIn(boolean remember, boolean correct) {
        rememberLogin = remember;
        request(() -> {
            api = api.withoutSession();
            boolean challenge = api.login(remember, !correct);
            if (!correct) return () -> credentials(bad_login);
            if (challenge) return () -> factor(null);
            return authorized();
        });
    }

    private void submit(boolean correct) {
        request(() -> {
            api.code(correct ? LessonApi.Sample.FIRST : LessonApi.Sample.INVALID);
            if (!correct) return () -> factor(bad_code);
            return authorized();
        });
    }

    private void logout() {
        request(() -> {
            api.logout();
            store.clear();
            return () -> credentials(null);
        });
    }

    private Runnable authorized() throws Exception {
        if (!api.signedIn()) throw new IllegalStateException();
        if (api.renewal() == null) store.clear();
        else store.save(api.renewal());
        try (LessonGame game = LessonGame.enter(api.ticket())) {
            if (!game.roles().stream().map(LessonMessages.Role::name)
                    .collect(java.util.stream.Collectors.toList()).equals(java.util.List.of("LumenFox", "AsterOwl"))) throw new IllegalStateException();
            String names = game.roles().get(0).name() + "\n" + game.roles().get(1).name();
            return () -> page(signed_in, "Offline Lab · TCP\n" + names, play, () -> {
                next = null;
                UnityPlayer.UnitySendMessage("LessonGate", "OnClick", "");
            }, this::logout, null);
        }
    }

    private void request(java.util.concurrent.Callable<Runnable> action) {
        next = null;
        label("Body", waiting);
        worker.execute(() -> {
            Runnable result;
            try {
                result = action.call();
            } catch (Exception | AssertionError failure) {
                result = () -> {
                    home();
                    label("Status", "[cc2020]" + lesson_error + "[-]");
                };
            }
            Runnable show = result;
            runOnUiThread(() -> {
                if (!isDestroyed() && !isFinishing()) show.run();
            });
        });
    }

    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}

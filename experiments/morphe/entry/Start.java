package lab.pwm.dialog;

import android.app.Activity;
import static lab.pwm.dialog.Words.*;

import android.content.SharedPreferences;
import android.content.Intent;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import java.security.cert.X509Certificate;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLHandshakeException;
import lab.pwm.trust.PeerTrust;

/** Local-only order check on API 34 with a disposable lesson account. */
public final class Start extends Activity implements SurfaceHolder.Callback {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private MediaPlayer movie;
    private LessonApi api;
    private Renewal store;
    private boolean started;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        store = new Renewal(this);
        SurfaceView view = new SurfaceView(this);
        view.getHolder().addCallback(this);
        view.setOnClickListener(v -> endMovie());
        setContentView(view);
    }

    @Override public void surfaceCreated(SurfaceHolder holder) {
        if (started) return;
        movie = new MediaPlayer();
        try (var fd = getAssets().openFd("pwm/CG_FIRST.mp4")) {
            movie.setDisplay(holder);
            movie.setDataSource(fd);
            movie.setOnPreparedListener(MediaPlayer::start);
            movie.setOnCompletionListener(p -> endMovie());
            movie.setOnErrorListener((p, what, extra) -> { finish(); return true; });
            movie.prepareAsync();
        } catch (Exception failure) {
            finish();
        }
    }

    @Override public void surfaceDestroyed(SurfaceHolder holder) {
        if (movie != null) movie.release();
        movie = null;
    }

    @Override public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {}

    private void endMovie() {
        if (started || movie == null) return;
        started = true;
        movie.release();
        movie = null;
        setContentView(new android.view.View(this));
        prefs = getSharedPreferences("lesson-server", MODE_PRIVATE);
        rememberHost = prefs.getBoolean("host", false);
        if (rememberHost) discover();
        else forms.serverPage(null);
    }

    private final Forms forms = new Forms(this);
    private SharedPreferences prefs;
    boolean rememberHost;
    boolean rememberLogin;

    void discover() {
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
        return () -> forms.approve(previous, hex, () -> request(() -> retry(root, hex)));
    }

    private Runnable retry(X509Certificate root, String hex) throws Exception {
        api = new LessonApi(new PeerTrust(root).factory());
        return connected(api.serverName(), hex);
    }

    private Runnable connected(String name, String hex) throws Exception {
        if (!"Offline Lab".equals(name)) throw new IllegalStateException();
        prefs.edit().putBoolean("host", rememberHost).putString("approved", hex).apply();
        String previous = store.read();
        if (previous != null) {
            if (api.resume(previous)) return authorized();
            store.clear();
        }
        return () -> forms.credentials(null);
    }

    void signIn(boolean remember, boolean correct) {
        rememberLogin = remember;
        request(() -> {
            api = api.withoutSession();
            boolean challenge = api.login(remember, !correct);
            if (!correct) return () -> forms.credentials(bad_login);
            if (challenge) return () -> forms.factor(null);
            return authorized();
        });
    }

    void submit(boolean correct) {
        request(() -> {
            api.code(correct ? LessonApi.Sample.FIRST : LessonApi.Sample.INVALID);
            if (!correct) return () -> forms.factor(bad_code);
            return authorized();
        });
    }

    void logout() {
        request(() -> {
            api.logout();
            store.clear();
            return () -> forms.credentials(null);
        });
    }

    private Runnable authorized() throws Exception {
        if (!api.signedIn()) throw new IllegalStateException();
        if (api.renewal() == null) store.clear();
        else store.save(api.renewal());
        try (LessonGame game = LessonGame.enter(api.ticket())) {
            String names = String.join("\n", game.roles().stream().map(LessonMessages.Role::name).collect(java.util.stream.Collectors.toList()));
            return () -> forms.roster(names, () -> {
                startActivity(new Intent(Intent.ACTION_MAIN)
                        .setClassName(this, "com.wanmei.pwim.UnityPlayerActivity"));
                finish();
            });
        }
    }

    private void request(java.util.concurrent.Callable<Runnable> action) {
        worker.execute(() -> {
            Runnable next;
            try {
                next = action.call();
            } catch (javax.net.ssl.SSLException failure) {
                next = () -> forms.serverPage(invalid);
            } catch (Exception | AssertionError failure) {
                next = () -> forms.serverPage(lesson_error);
            }
            Runnable result = next;
            runOnUiThread(() -> {
                if (!isDestroyed() && !isFinishing()) result.run();
            });
        });
    }

    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}

package lab.pwm.dialog;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;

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
        request(this::connect);
    }

    private Runnable connect() throws Exception {
        KeyStore roots = KeyStore.getInstance(KeyStore.getDefaultType());
        roots.load(null, null);
        try (var input = getAssets().open("pwm/ca.pem")) {
            roots.setCertificateEntry("lesson", CertificateFactory.getInstance("X.509").generateCertificate(input));
        }
        var factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        factory.init(roots);
        var tls = SSLContext.getInstance("TLS");
        tls.init(null, factory.getTrustManagers(), null);
        api = new LessonApi(tls.getSocketFactory());
        if (!"Offline Lab".equals(api.serverName())) throw new IllegalStateException();
        String previous = store.read();
        if (previous != null) {
            if (api.resume(previous)) return authorized();
            store.clear();
        }
        return () -> new AlertDialog.Builder(this).setTitle("Offline Lab · " + LessonApi.ADDRESS)
                .setMessage("Учебный вход · lesson")
                .setNegativeButton("Назад", (d, i) -> finish())
                .setPositiveButton("Войти", (d, i) -> request(() ->
                        api.login(true, false) ? () -> factor(false) : authorized()))
                .setOnCancelListener(d -> finish()).show();
    }

    private void factor(boolean invalid) {
        new AlertDialog.Builder(this).setTitle("Одноразовый код")
                .setMessage(invalid ? "Неверный одноразовый код" : "Тестовый профиль · lesson")
                .setNegativeButton("Назад", (d, i) -> request(this::connect))
                .setNeutralButton("000000", (d, i) -> request(() -> {
                    api.code(LessonApi.Sample.INVALID);
                    return () -> factor(true);
                }))
                .setPositiveButton("287082", (d, i) -> request(() -> {
                    api.code(LessonApi.Sample.FIRST);
                    return authorized();
                })).setOnCancelListener(d -> finish()).show();
    }

    private Runnable authorized() throws Exception {
        if (!api.signedIn()) throw new IllegalStateException();
        store.save(api.renewal());
        return () -> {
            startActivity(new Intent(Intent.ACTION_MAIN)
                    .setClassName(this, "com.wanmei.pwim.UnityPlayerActivity"));
            finish();
        };
    }

    private void request(java.util.concurrent.Callable<Runnable> action) {
        worker.execute(() -> {
            Runnable next;
            try {
                next = action.call();
            } catch (Exception | AssertionError failure) {
                next = () -> new AlertDialog.Builder(this).setTitle("Вход не выполнен")
                        .setNegativeButton("Назад", (d, i) -> finish())
                        .setPositiveButton("Повторить", (d, i) -> request(this::connect))
                        .setOnCancelListener(d -> finish()).show();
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
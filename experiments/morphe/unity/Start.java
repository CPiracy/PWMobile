package lab.pwm.dialog;

import android.app.Activity;
import android.content.Intent;
import android.media.MediaPlayer;
import android.os.Bundle;
import android.view.SurfaceHolder;
import android.view.SurfaceView;

/** Local-only order check on API 34 with a disposable lesson account. */
public final class Start extends Activity implements SurfaceHolder.Callback {
    private MediaPlayer movie;
    private boolean started;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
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
        startActivity(new Intent(this, World.class));
        finish();
    }
}

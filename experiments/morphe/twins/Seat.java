package lab.pwm.twins;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.InputStream;
import java.net.ConnectException;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.FutureTask;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

import static lab.pwm.twins.R.string.*;

/** One isolated test installation. Only the instrumentation supplies the letter A or B. */
public final class Seat extends Activity {
    private String label;
    private LinearLayout panel;
    private int screen;
    private String player = "-";
    private int day;
    TextView title, status, owner, memory;
    volatile FutureTask<Void> waiting;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        label = getIntent().getStringExtra("seat");
        if (!"A".equals(label) && !"B".equals(label)) throw new IllegalArgumentException("Expected A or B");
        panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(24, 24, 24, 24);
        setContentView(panel);
        if (rememberedHere()) request(resume);
        else render(login);
    }

    private boolean rememberedHere() {
        return getPreferences(MODE_PRIVATE).getBoolean("saved", false);
    }

    private void request(int action) {
        waiting = new FutureTask<>(() -> {
            try {
                JSONObject reply = fetch(getResources().getResourceEntryName(action));
                int next = switch (reply.getString("screen")) {
                    case "ready" -> ready;
                    case "playing" -> playing;
                    case "pending" -> pending;
                    case "login" -> login;
                    case "replaced" -> replaced;
                    default -> throw new IllegalStateException("Unknown screen");
                };
                if (!getPreferences(MODE_PRIVATE).edit().putBoolean("saved", next != login).commit())
                    throw new IllegalStateException("Could not save simulation");
                String activeSeat = reply.getString("player");
                int today = reply.getInt("day");
                runOnUiThread(() -> {
                    player = activeSeat;
                    day = today;
                    render(next);
                });
            } catch (ConnectException disconnected) {
                runOnUiThread(() -> render(retry));
            }
            return null;
        });
        panel.removeAllViews();
        new Thread(waiting, "exercise").start();
    }

    private JSONObject fetch(String action) throws Exception {
        URL url = new URL("https://127.0.0.1:19544/" + label + "/" + action);
        HttpsURLConnection http = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        try {
            http.setInstanceFollowRedirects(false);
            http.setUseCaches(false);
            http.setConnectTimeout(2500);
            http.setReadTimeout(2500);
            http.setRequestMethod("POST");
            if (http.getResponseCode() != 200) throw new IllegalStateException("Exercise endpoint failed");
            try (InputStream input = http.getInputStream()) {
                return new JSONObject(new String(input.readAllBytes(), StandardCharsets.UTF_8));
            }
        } finally {
            http.disconnect();
        }
    }

    private TextView line(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(17);
        panel.addView(view);
        return view;
    }

    private void button(int id) {
        Button button = new Button(this);
        button.setText(id);
        button.setTag(getResources().getResourceEntryName(id));
        button.setOnClickListener(v -> {
            if (id == login) {
                int count = getPreferences(MODE_PRIVATE).getInt("count", 0);
                if (!getPreferences(MODE_PRIVATE).edit().putInt("count", count + 1).commit())
                    throw new IllegalStateException("Could not save counter");
                render(code);
            } else request(id);
        });
        panel.addView(button);
    }

    private void render(int next) {
        screen = next;
        panel.removeAllViews();
        int count = getPreferences(MODE_PRIVATE).getInt("count", 0);
        title = line(getString(summary, label, day, count));
        status = line(getString(screen));
        memory = line(getString(rememberedHere() ? remembered : forgotten));
        owner = line(getString(active, player));
        if (screen == login || screen == code) button(screen);
        if (screen == ready || screen == replaced) button(play);
        if (screen == pending) button(accept);
        if (rememberedHere()) {
            button(resume);
            button(logout);
        }
    }
}

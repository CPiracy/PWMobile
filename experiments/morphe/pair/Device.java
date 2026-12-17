package lab.pwm.pair;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import static lab.pwm.pair.R.string.*;

/** Two real tasks inside one process, each with a separate saved UI state. */
public abstract class Device extends Activity {
    public static final class A extends Device {}
    public static final class B extends Device {}

    static volatile Device foreground;
    static String player;
    private SharedPreferences world;
    private SharedPreferences local;
    String label;
    TextView title;
    TextView state;
    TextView memory;
    TextView owner;
    private LinearLayout panel;
    private int screen;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        label = this instanceof A ? "A" : "B";
        world = getSharedPreferences("simulation", MODE_PRIVATE);
        local = getSharedPreferences(label, MODE_PRIVATE);
        ScrollView scroll = new ScrollView(this);
        panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(24, 12, 24, 12);
        scroll.addView(panel);
        setContentView(scroll);
        reconnect();
    }

    @Override public void onResume() {
        super.onResume();
        if (screen == playing && !label.equals(player)) screen = replaced;
        render();
        foreground = this;
    }

    @Override public void onPause() {
        if (foreground == this) foreground = null;
        super.onPause();
    }

    private int day() {
        return world.getInt("day", 0);
    }

    private boolean valid() {
        return day() < world.getInt(label, 0);
    }

    private static void save(SharedPreferences.Editor editor) {
        if (!editor.commit()) throw new IllegalStateException("Could not save simulation");
    }

    private void reconnect() {
        if (!local.getBoolean("saved", false) || !valid()) {
            save(local.edit().putBoolean("saved", false));
            screen = login;
            return;
        }
        save(world.edit().putInt(label, day() + 3));
        screen = label.equals(player) ? playing : ready;
    }

    private void act(int id) {
        if (id == switch_device) {
            startActivity(new Intent(this, this instanceof A ? B.class : A.class));
            return;
        }
        if (id == login) {
            save(local.edit().putInt("count", local.getInt("count", 0) + 1));
            screen = code;
        } else if (id == code) {
            save(world.edit().putInt(label, day() + 3));
            save(local.edit().putBoolean("saved", true));
            screen = ready;
        } else if (id == play) {
            if (valid()) screen = pending;
            else reconnect();
        } else if (id == accept) {
            if (valid()) {
                player = label;
                screen = playing;
            } else reconnect();
        } else if (id == resume) {
            reconnect();
        } else if (id == pause) {
            save(world.edit().putInt("day", day() + 2));
        } else if (id == offline) {
            screen = retry;
        } else if (id == revoke || id == logout) {
            save(world.edit().remove(label));
            if (label.equals(player)) player = null;
            if (id == logout) reconnect();
        }
        render();
    }

    private TextView line(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(17);
        panel.addView(view);
        return view;
    }

    private void button(int id) {
        Button action = new Button(this);
        action.setText(id);
        action.setTag(id);
        action.setOnClickListener(v -> act(id));
        panel.addView(action);
    }

    private void render() {
        panel.removeAllViews();
        title = line(getString(summary, label, day(), local.getInt("count", 0)));
        state = line(getString(screen));
        boolean saved = local.getBoolean("saved", false);
        memory = line(getString(saved ? remembered : forgotten));
        owner = line(getString(active, player == null ? "—" : player));
        if (screen == login || screen == code) button(screen);
        if (screen == ready || screen == replaced) button(play);
        if (screen == pending) button(accept);
        button(switch_device);
        if (saved) {
            button(resume);
            button(offline);
            button(revoke);
            button(logout);
        }
        button(pause);
    }
}

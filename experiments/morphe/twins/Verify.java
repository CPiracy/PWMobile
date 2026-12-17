package lab.pwm.twins;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Button;
import java.util.concurrent.TimeUnit;
import static lab.pwm.twins.R.string.*;

/** Check rendered texts after an optional sequence of actual button taps. */
public final class Verify extends Instrumentation {
    private Bundle args;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        this.args = args;
        start();
    }

    private void settled(Seat seat) throws Exception {
        if (seat.waiting != null) seat.waiting.get(7, TimeUnit.SECONDS);
        waitForIdleSync();
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            String name = args.getString("seat");
            Seat seat = (Seat) startActivitySync(new Intent(getTargetContext(), Seat.class)
                    .putExtra("seat", name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            settled(seat);
            for (String action : args.getString("steps", "").split(",")) {
                if (action.isEmpty()) continue;
                runOnMainSync(() -> {
                    Button button = seat.getWindow().getDecorView().findViewWithTag(action);
                    if (button == null || !button.performClick()) throw new AssertionError(action);
                });
                settled(seat);
            }
            String screen = args.getString("screen");
            int resource = seat.getResources().getIdentifier(screen, "string", seat.getPackageName());
            int day = Integer.parseInt(args.getString("day"));
            int count = Integer.parseInt(args.getString("count"));
            String player = args.getString("player");
            boolean saved = Boolean.parseBoolean(args.getString("saved"));
            if (resource == 0 || !seat.status.getText().equals(seat.getString(resource))
                    || !seat.title.getText().equals(seat.getString(summary, name, day, count))
                    || !seat.memory.getText().equals(seat.getString(saved ? remembered : forgotten))
                    || !seat.owner.getText().equals(seat.getString(active, player))) {
                throw new AssertionError(seat.title.getText() + " " + seat.status.getText() + " "
                        + seat.memory.getText() + " " + seat.owner.getText());
            }
            result.putString("result", "PASS " + name + " " + screen);
            finish(-1, result);
        } catch (Throwable failure) {
            result.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, result);
        }
    }
}

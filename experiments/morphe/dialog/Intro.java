package lab.pwm.dialog;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.TextView;

/** Baseline launcher for the unpatched offline exercise. */
public final class Intro extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        TextView instructions = new TextView(this);
        instructions.setText(R.string.instructions);
        instructions.setGravity(Gravity.CENTER);
        instructions.setTextSize(18);
        setContentView(instructions);
    }
}

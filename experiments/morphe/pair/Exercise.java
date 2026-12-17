package lab.pwm.pair;

import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import android.widget.Button;
import java.util.Objects;

import static lab.pwm.pair.R.string.*;

/** Exercise the visible buttons and compare each task's actual text. */
public final class Exercise extends Instrumentation {
    private String phase;
    private Device device;
    private int checks;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        phase = args.getString("phase", "");
        start();
    }

    private void check(boolean passed, String label) {
        if (!passed) throw new AssertionError(phase + ": " + label);
        checks++;
    }

    private void tap(int action) {
        runOnMainSync(() -> {
            Button button = device.getWindow().getDecorView().findViewWithTag(action);
            if (button == null || !button.performClick()) throw new AssertionError(device.getString(action));
        });
        waitForIdleSync();
    }

    private void other() {
        Device previous = device;
        tap(switch_device);
        long end = SystemClock.elapsedRealtime() + 5000;
        while ((Device.foreground == null || Device.foreground == previous) && SystemClock.elapsedRealtime() < end) {
            SystemClock.sleep(20);
        }
        device = Objects.requireNonNull(Device.foreground);
        waitForIdleSync();
        check(device.getTaskId() != previous.getTaskId(), "distinct tasks");
        check(!previous.label.equals(device.label), "distinct device");
    }

    private void expect(String label, int day, int count, int screen, boolean saved, String player) {
        check(device.title.getText().toString().equals(device.getString(summary, label, day, count)), "identity");
        check(device.state.getText().toString().equals(device.getString(screen)), "screen " + device.state.getText());
        check(device.memory.getText().toString().equals(device.getString(saved ? remembered : forgotten)), "memory");
        check(device.owner.getText().toString().equals(device.getString(active, player)), "active player");
    }

    private void prepare() {
        expect("A", 0, 0, login, false, "—");
        tap(login);
        expect("A", 0, 1, code, false, "—");
        tap(code);
        tap(play);
        tap(accept);
        expect("A", 0, 1, playing, true, "A");
        other();
        expect("B", 0, 0, login, false, "A");
        tap(login);
        tap(code);
        expect("B", 0, 1, ready, true, "A");
        tap(play);
        expect("B", 0, 1, pending, true, "A");
        other();
        expect("A", 0, 1, playing, true, "A");
        other();
        tap(accept);
        expect("B", 0, 1, playing, true, "B");
        other();
        expect("A", 0, 1, replaced, true, "B");
        tap(pause);
        tap(offline);
        expect("A", 2, 1, retry, true, "B");
        tap(resume);
        expect("A", 2, 1, ready, true, "B");
        tap(play);
        expect("A", 2, 1, pending, true, "B");
    }

    private void restart(boolean revokeB) {
        expect("A", 2, 1, ready, true, "—");
        other();
        expect("B", 2, 1, ready, true, "—");
        if (!revokeB) {
            tap(play);
            tap(accept);
            expect("B", 2, 1, playing, true, "B");
            return;
        }
        other();
        tap(play);
        tap(accept);
        other();
        tap(revoke);
        tap(offline);
        expect("B", 2, 1, retry, true, "A");
        tap(resume);
        expect("B", 2, 1, login, false, "A");
        other();
        expect("A", 2, 1, playing, true, "A");
        tap(logout);
        expect("A", 2, 1, login, false, "—");
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try {
            device = (Device) startActivitySync(new Intent(getTargetContext(), Device.A.class)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            waitForIdleSync();
            if ("prepare".equals(phase)) prepare();
            else if ("restart".equals(phase)) restart(false);
            else if ("reboot".equals(phase)) restart(true);
            else throw new AssertionError("Choose prepare, restart or reboot");
            output.putString("result", "PASS " + phase + " " + checks + " checks");
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, output);
        }
    }
}

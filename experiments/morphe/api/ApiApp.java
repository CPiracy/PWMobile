package lab.pwm.dialog;

import android.app.AlertDialog;
import android.app.Application;
import android.widget.CheckBox;
import android.widget.TextView;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLException;

import static android.content.DialogInterface.BUTTON_POSITIVE;
import static lab.pwm.dialog.Lab.Screen.*;
import static lab.pwm.dialog.R.string.*;

/** Connect the launcher of this APK only. The offline exercise retains the default entry point. */
public final class ApiApp extends Application implements Lab.Entry {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    volatile boolean manualExercise;

    @Override public boolean open(Lab activity) {
        if (manualExercise) return false;
        new Flow(activity).start();
        return true;
    }

    private enum Action { OPEN, CONNECT, LOGIN, CODE, PLAY, LOGOUT }

    private final class Flow {
        private final Lab lab;
        private final Renewal saved = new Renewal(ApiApp.this);
        private final TextView message;
        private LessonApi api = new LessonApi();
        private String display = LessonApi.ADDRESS;

        Flow(Lab activity) {
            lab = activity;
            message = new TextView(lab);
            message.setGravity(android.view.Gravity.CENTER);
            lab.setContentView(message);
            lab.ui = lab;
            lab.onAction = screen -> submit(switch (screen) {
                case SERVER -> Action.CONNECT;
                case LOGIN -> Action.LOGIN;
                case CODE -> Action.CODE;
                case DONE -> Action.LOGOUT;
                default -> throw new AssertionError("Unexpected action");
            });
            lab.onBack = this::cancel;
        }

        void start() {
            submit(Action.OPEN);
        }

        private void cancel() {
            if (lab.screen == SERVER || lab.screen == DONE) {
                lab.finish();
                return;
            }
            api = new LessonApi();
            show(lab.screen == CODE ? LOGIN : SERVER, 0);
        }

        private void show(Lab.Screen screen, int error) {
            if (lab.isFinishing() || lab.isDestroyed()) return;
            message.setText(lesson);
            lab.host = screen == SERVER ? LessonApi.ADDRESS : display;
            lab.show(screen, error);
            if (screen == SERVER) {
                lab.fields.removeViewAt(lab.fields.getChildCount() - 1);
            } else if (screen == LOGIN) {
                CheckBox choice = (CheckBox) lab.fields.getChildAt(lab.fields.getChildCount() - 1);
                choice.setText(remember_lesson);
            } else if (screen == DONE) {
                lab.current.setTitle(error == 0 ? ready : error);
                lab.current.getButton(BUTTON_POSITIVE).setText(sign_out);
            }
        }

        private void post(Lab.Screen screen, int error) {
            lab.runOnUiThread(() -> show(screen, error));
        }

        private void offerPlay() {
            if (lab.isFinishing() || lab.isDestroyed()) return;
            message.setText(lesson);
            lab.current = new AlertDialog.Builder(lab)
                    .setTitle(signed_in)
                    .setMessage(display)
                    .setPositiveButton(play, (dialog, id) -> submit(Action.PLAY))
                    .setNegativeButton(sign_out, (dialog, id) -> submit(Action.LOGOUT))
                    .setOnCancelListener(dialog -> lab.finish())
                    .show();
        }

        private void submit(Action action) {
            message.setText(waiting);
            boolean remember = lab.rememberSignIn;
            Lab.Screen retry = action == Action.LOGOUT || action == Action.PLAY ? DONE : SERVER;
            worker.execute(() -> {
                try {
                    advance(action, remember);
                } catch (SSLException failure) {
                    post(retry, invalid);
                } catch (java.net.SocketException | java.net.SocketTimeoutException failure) {
                    post(retry, offline);
                } catch (Exception | AssertionError failure) {
                    post(retry, lesson_error);
                }
            });
        }

        private void advance(Action action, boolean remember) throws Exception {
            switch (action) {
                case OPEN, CONNECT -> {
                    api = new LessonApi();
                    String previous;
                    try {
                        previous = saved.read();
                    } catch (Exception failure) {
                        saved.clear();
                        post(SERVER, lesson_error);
                        return;
                    }
                    if (action == Action.OPEN && previous == null) {
                        post(SERVER, 0);
                        return;
                    }
                    display = api.serverName() + " · " + LessonApi.ADDRESS;
                    if (previous == null) {
                        post(LOGIN, 0);
                        return;
                    }
                    if (!api.resume(previous)) {
                        saved.clear();
                        post(LOGIN, expired);
                        return;
                    }
                }
                case LOGIN -> {
                    if (api.login(remember, false)) {
                        post(CODE, 0);
                        return;
                    }
                }
                case CODE -> api.code(false);
                case PLAY -> {
                    api.ticket();
                    post(DONE, 0);
                    return;
                }
                case LOGOUT -> {
                    api.logout();
                    saved.clear();
                    post(LOGIN, 0);
                    return;
                }
                default -> throw new AssertionError("Unexpected action");
            }
            if (api.renewal() != null) saved.save(api.renewal());
            lab.runOnUiThread(this::offerPlay);
        }
    }
}

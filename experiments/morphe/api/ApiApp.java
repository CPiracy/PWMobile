package lab.pwm.dialog;

import android.app.AlertDialog;
import android.app.Application;
import android.content.SharedPreferences;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.TextView;
import java.io.IOException;
import java.security.cert.X509Certificate;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLHandshakeException;
import lab.pwm.trust.PeerTrust;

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

    private enum Action { OPEN, CONNECT, APPROVE, LOGIN, CODE, PLAY, LOGOUT }

    private final class Flow {
        private static final String APPROVED = "approved:" + LessonApi.ADDRESS;
        private final Lab lab;
        private final AuthAdapter auth;
        private final Renewal saved = new Renewal(ApiApp.this);
        private final SharedPreferences servers = getSharedPreferences("lesson-server", MODE_PRIVATE);
        private final TextView message;
        private LessonApi api = new LessonApi();
        private X509Certificate pending;
        private String display = LessonApi.ADDRESS;
        private LessonGame active;
        private boolean busy;

        Flow(Lab activity) {
            lab = activity;
            message = new TextView(lab);
            message.setGravity(android.view.Gravity.CENTER);
            lab.setContentView(message);
            lab.ui = lab;
            lab.rememberHost = servers.getBoolean(LessonApi.ADDRESS, false);
            auth = new AuthAdapter(
                    () -> submit(Action.LOGIN),
                    () -> submit(Action.LOGOUT),
                    () -> offerPlay(0),
                    ignored -> authReady(),
                    ignored -> post(LOGIN, 0));
            lab.onAction = screen -> {
                switch (screen) {
                    case SERVER -> submit(Action.CONNECT);
                    case TRUST -> submit(Action.APPROVE);
                    case LOGIN -> auth.doLogin();
                    case CODE -> submit(Action.CODE);
                    case DONE -> auth.doLogout();
                    default -> throw new AssertionError("Unexpected action");
                }
            };
            lab.onBack = this::cancel;
            lab.onFinish = this::leave;
        }

        void start() {
            submit(Action.OPEN);
        }

        private void cancel() {
            if (lab.screen == SERVER || lab.screen == DONE) {
                lab.finish();
                return;
            }
            pending = null;
            api = api.withoutSession();
            show(lab.screen == CODE ? LOGIN : SERVER, 0);
        }

        private void show(Lab.Screen screen, int error) {
            if (lab.isFinishing() || lab.isDestroyed()) return;
            busy = false;
            message.setText(lesson);
            lab.host = screen == SERVER || screen == TRUST ? LessonApi.ADDRESS : display;
            lab.show(screen, error);
            if (screen == LOGIN) {
                CheckBox choice = (CheckBox) lab.fields.getChildAt(lab.fields.getChildCount() - 1);
                choice.setText(remember_lesson);
            } else if (screen == DONE) {
                lab.current.setTitle(error == 0 ? ready : error);
                if (error == 0 && active != null && !active.roles().isEmpty()) {
                    lab.current.setTitle(role_list);
                    for (LessonMessages.Role role : active.roles()) {
                        Button row = new Button(lab);
                        row.setAllCaps(false);
                        row.setText(lab.getString(role_entry, Long.toString(role.id()), role.name()));
                        row.setEnabled(false);
                        row.setClickable(false);
                        lab.fields.addView(row);
                    }
                }
                lab.current.getButton(BUTTON_POSITIVE).setText(sign_out);
            }
        }

        private void post(Lab.Screen screen, int error) {
            lab.runOnUiThread(() -> {
                if (screen == LOGIN) lab.rememberSignIn = false;
                show(screen, error);
            });
        }

        private void authReady() {
            lab.runOnUiThread(auth::enterUserCenter);
        }

        private void offerPlay(int warning) {
            if (lab.isFinishing() || lab.isDestroyed()) return;
            busy = false;
            if (lab.current != null) lab.current.dismiss();
            message.setText(lesson);
            lab.current = new AlertDialog.Builder(lab)
                    .setTitle(warning == 0 ? signed_in : warning)
                    .setMessage(display)
                    .setPositiveButton(play, (dialog, id) -> submit(Action.PLAY))
                    .setNegativeButton(sign_out, (dialog, id) -> auth.doLogout())
                    .setOnCancelListener(dialog -> lab.finish())
                    .show();
        }

        private void leave() {
            LessonGame game = active;
            active = null;
            if (game != null) worker.execute(game::close);
        }

        private void playing(LessonGame game) {
            if (lab.isFinishing() || lab.isDestroyed()) {
                worker.execute(game::close);
                return;
            }
            active = game;
            show(DONE, 0);
            new Thread(() -> {
                try {
                    game.awaitDisconnect();
                } catch (IOException closed) {
                    game.close();
                }
                lab.runOnUiThread(() -> {
                    if (active == game) {
                        leave();
                        offerPlay(disconnected);
                    }
                });
            }, "lesson-disconnect").start();
        }

        private void submit(Action action) {
            if (busy || lab.isFinishing() || lab.isDestroyed()) return;
            busy = true;
            if (action == Action.LOGOUT) leave();
            message.setText(waiting);
            boolean remember = lab.rememberSignIn;
            boolean rememberServer = lab.rememberHost;
            Lab.Screen retry = action == Action.LOGOUT ? DONE : SERVER;
            worker.execute(() -> {
                try {
                    advance(action, remember, rememberServer);
                } catch (SSLException failure) {
                    post(retry, invalid);
                } catch (java.net.SocketException | java.net.SocketTimeoutException failure) {
                    if (action == Action.PLAY) lab.runOnUiThread(() -> offerPlay(offline));
                    else post(retry, offline);
                } catch (Exception | AssertionError failure) {
                    post(retry, lesson_error);
                }
            });
        }

        /** Retry the same button once, only for this installation's saved sign-in. */
        private void authorized(Action action) throws Exception {
            try {
                perform(action);
            } catch (LessonApi.SessionRequired denied) {
                String previous = api.renewal();
                if (previous == null || !previous.equals(saved.read())) throw denied;
                if (!api.resume(previous)) {
                    saved.clear();
                    throw denied;
                }
                saved.save(api.renewal());
                perform(action);
            }
        }

        private void perform(Action action) throws Exception {
            if (action == Action.LOGOUT) {
                api.logout();
                saved.clear();
                auth.onLogout("");
                return;
            }
            String ticket = api.ticket();
            try {
                LessonGame game = LessonGame.enter(ticket);
                lab.runOnUiThread(() -> playing(game));
            } catch (IOException failure) {
                lab.runOnUiThread(() -> offerPlay(disconnected));
            }
        }

        private String fingerprint(X509Certificate certificate) throws Exception {
            byte[] digest = java.security.MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
            return java.util.HexFormat.of().withUpperCase().formatHex(digest);
        }

        private boolean discover(Action action, boolean rememberServer) throws Exception {
            X509Certificate root = pending;
            pending = null;
            if (action == Action.APPROVE) {
                if (root == null) throw new SSLException("No pending certificate");
            } else if (getResources().getBoolean(R.bool.first_contact)) {
                PeerTrust observer = new PeerTrust(null);
                api = new LessonApi(observer.factory());
                try {
                    acceptServer(api.serverName(), null, rememberServer);
                    return true;
                } catch (SSLHandshakeException failure) {
                    try (var reference = getResources().openRawResource(R.raw.lesson_ca)) {
                        root = observer.verifiedRoot(failure, reference);
                    }
                }
                String digest = fingerprint(root);
                if (!digest.equals(servers.getString(APPROVED, null))) {
                    pending = root;
                    lab.runOnUiThread(() -> {
                        lab.scenario = first;
                        lab.presented = digest;
                        show(TRUST, 0);
                    });
                    return false;
                }
            } else {
                root = null;
            }
            api = root == null ? new LessonApi() : new LessonApi(new PeerTrust(root).factory());
            acceptServer(api.serverName(), root, rememberServer);
            return true;
        }

        private void acceptServer(String name, X509Certificate root, boolean rememberServer) throws Exception {
            if (!"Offline Lab".equals(name)) throw new IOException("Unexpected lesson server");
            display = name + " · " + LessonApi.ADDRESS;
            String digest = root == null ? null : fingerprint(root);
            if (!servers.edit().putString(APPROVED, digest).putBoolean(LessonApi.ADDRESS, rememberServer).commit()) {
                throw new IOException("Unable to save the server choice");
            }
        }

        private void advance(Action action, boolean remember, boolean rememberServer) throws Exception {
            switch (action) {
                case OPEN, CONNECT, APPROVE -> {
                    if (action == Action.OPEN && !rememberServer) {
                        post(SERVER, 0);
                        return;
                    }
                    if (!discover(action, rememberServer)) return;
                    String previous;
                    try {
                        previous = saved.read();
                    } catch (Exception failure) {
                        saved.clear();
                        post(SERVER, lesson_error);
                        return;
                    }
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
                case CODE -> api.code(lab.getIntent().getBooleanExtra("lesson_next_tick", false)
                        ? LessonApi.Sample.SECOND : LessonApi.Sample.FIRST);
                case PLAY, LOGOUT -> {
                    try {
                        authorized(action);
                    } catch (LessonApi.SessionRequired denied) {
                        api = api.withoutSession();
                        post(LOGIN, expired);
                    }
                    return;
                }
                default -> throw new AssertionError("Unexpected action");
            }
            if (api.renewal() != null) saved.save(api.renewal());
            if (!api.signedIn()) throw new IllegalStateException("Missing session");
            auth.onLogin(display);
        }
    }
}

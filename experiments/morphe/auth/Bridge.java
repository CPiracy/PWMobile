package lab.pwm.auth;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import com.unity3d.player.UnityPlayer;
import java.io.InputStream;
import java.lang.ref.WeakReference;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;
import lab.pwm.trust.ServerTrust;
import org.json.JSONObject;

/**
 * HTTPS authentication bridge for the local server.
 *
 * <p>Implements the approved contract from issue #278:
 * {@code POST /session}, {@code POST /session/totp},
 * {@code POST /session/refresh}, {@code DELETE /session},
 * {@code POST /session/ticket}.
 *
 * <p>The bridge is deliberately thin: it speaks HTTP/JSON to the local
 * server, stores a single refresh value, and emits the exact
 * {@code UnitySendMessage} calls that the original WPSDK callbacks produce.
 * No WPSDK class is touched.
 *
 * <p>Unity contract (mirrors {@code SDKService$3} and {@code SDKService$4}):
 * <ul>
 *   <li>Success: {@code UnitySendMessage("AndroidHelper", "onLogin", userId + "\t" + ticket)}</li>
 *   <li>Logout:  {@code UnitySendMessage("AndroidHelper", "OnSDKLogout", "succeed")}</li>
 * </ul>
 */
public final class Bridge {

    private static final String TAG = "PwmAuth";
    private static final String PREFS = "pwm-auth";
    private static final String DEFAULT_ADDRESS = "127.0.0.1:19545";
    private static final String KEY_RENEWAL = "renewal";
    private static final String KEY_ACCESS = "access_token";
    private final CdnSelection cdn = new CdnSelection();
    /** Domain returned as CDN address before the user signs in. */
    static final String INVALID_CDN = "invalid.invalid";

    private static final ExecutorService worker = Executors.newSingleThreadExecutor();
    private static final Handler main = new Handler(Looper.getMainLooper());

    private static volatile Bridge instance;
    /** Set when Unity requests doLogin; until then onLogin is held back. */
    private static volatile boolean loginReleased;
    /** Set once a game ticket was obtained; doLogin then only releases. */
    private static volatile boolean authCompleted;
    private static String holdUser;
    private static String holdToken;
    private final SharedPreferences prefs;
    private final ServerTrust trust;
    private static volatile WeakReference<Activity> owner = new WeakReference<>(null);
    private static WeakReference<AlertDialog> accountWindow = new WeakReference<>(null);

    private Bridge(android.app.Activity activity) {
        trust = new ServerTrust(activity);
        this.prefs = activity.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ------------------------------------------------------------------
    //  Static entry points called by the Override classes (via the Morphe patch)
    // ------------------------------------------------------------------

    /** Attach the current activity. Verify TLS on the worker before the first request. */
    public static synchronized void init(android.app.Activity activity) {
        if (instance == null) instance = new Bridge(activity);
        else instance.trust.attach(activity);
        owner = new WeakReference<>(activity);
    }

    /**
     * Starts the bridge from the stock activity if it is not up yet.
     *
     * <p>The stock {@code init()} stores the activity in the private static
     * {@code SDKService.unity3DActivity} field before any override runs.
     * The direct variant reaches this from the first jniCall or CDN getter;
     * the listener variant starts the bridge inside initSDK instead.
     */
    public static void ensureStarted() {
        if (instance != null) return;
        Activity activity = currentActivity();
        if (activity == null) return;
        init(activity);
        login();
    }

    private static Activity currentActivity() {
        Activity attached = owner.get();
        if (attached != null && !attached.isFinishing() && !attached.isDestroyed()) return attached;
        try {
            java.lang.reflect.Field field =
                    com.wm.shh.zx.SDKService.class.getDeclaredField("unity3DActivity");
            field.setAccessible(true);
            Object value = field.get(null);
            if (value instanceof Activity activity && !activity.isFinishing() && !activity.isDestroyed()) {
                return activity;
            }
        } catch (ReflectiveOperationException | SecurityException e) {
            Log.w(TAG, "Activity unavailable", e);
        }
        return null;
    }

    /**
     * Whether the bridge instance is up.
     *
     * @return true once {@link #init} succeeded
     */
    public static boolean isReady() {
        return instance != null;
    }

    /**
     * CDN address for the game downloader, delivered by the server in the
     * game ticket response.
     *
     * <p>Before sign-in the value is unknown, so an invalid domain is
     * returned and downloads fail fast. After sign-in the server-sent value
     * is served. Nothing is hard-coded in the client.
     *
     * @return the CDN address, or the invalid domain before sign-in
     */
    public static String cdnUrlList() {
        Bridge b = instance;
        String url = b == null ? null : b.cdn.urlFor(b.address());
        return url == null ? INVALID_CDN : url;
    }

    /**
     * Starts the login flow.
     * Called from {@code SDKServiceOverride.doLogin()} which replaces
     * {@code SDKService.doLogin()}.
     *
     * <p>If a valid refresh token exists, resumes the session silently.
     * Otherwise performs a fresh login with the fixed test credentials.
     * On success emits {@code onLogin} to Unity with the game ticket.
     */
    public static void login() {
        if (authCompleted) {
            // Pre-login already holds or sent the callback; a doLogin
            // request only releases it, without issuing a second ticket.
            releaseOnLogin();
            return;
        }
        worker.execute(() -> {
            try {
                Bridge bridge = require();
                if (bridge.tryResume()) {
                    bridge.finishLogin();
                    return;
                }
                JSONObject session = bridge.exchange("POST", "/session",
                        new JSONObject()
                                .put("account_id", "lesson")
                                .put("password", "only-a-lab-example")
                                .put("remember", true),
                        false, 201, 202);
                if (session == null || session.has("challenge_id")) {
                    // 202: TOTP challenge
                    if (session != null && session.has("challenge_id")) {
                        String challengeId = session.getString("challenge_id");
                        bridge.exchange("POST", "/session/totp",
                                new JSONObject()
                                        .put("challenge_id", challengeId)
                                        .put("code", "287082"),
                                false, 201);
                    }
                }
                bridge.finishLogin();
            } catch (Exception e) {
                Log.w(TAG, "Login failed", e);
                require().onLoginFail(0, e.getMessage());
            }
        });
    }

    /**
     * Starts the logout flow.
     * Called from {@code SDKServiceOverride.doLogout()} which replaces
     * {@code SDKService.doLogout()}.
     *
     * <p>On success emits {@code OnSDKLogout} to Unity.
     */
    static void logout() {
        worker.execute(() -> {
            try {
                Bridge bridge = require();
                bridge.exchange("DELETE", "/session", null, true, 204);
                bridge.prefs.edit().remove(KEY_RENEWAL).remove(KEY_ACCESS).apply();
                bridge.cdn.clear();
                authCompleted = false;
                bridge.onLogoutSuccess();
            } catch (Exception e) {
                Log.w(TAG, "Logout failed", e);
                require().onLogoutFail();
            }
        });
    }

    /** Show the current server and local sign-in state without starting a login. */
    static void userCenter() {
        main.post(() -> {
            Activity activity = currentActivity();
            if (activity == null) return;
            AlertDialog current = accountWindow.get();
            if (current != null && current.isShowing()) return;
            SharedPreferences settings = activity.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String server = settings.getString("address", DEFAULT_ADDRESS);
            String state = authCompleted ? "Вход выполнен" : "Вход не выполнен";
            AlertDialog dialog = new AlertDialog.Builder(activity)
                    .setTitle("Аккаунт")
                    .setMessage("Сервер: " + server + "\n" + state)
                    .setPositiveButton("Закрыть", null)
                    .show();
            accountWindow = new WeakReference<>(dialog);
        });
    }

    // ------------------------------------------------------------------
    //  Internal
    // ------------------------------------------------------------------

    private static Bridge require() {
        Bridge b = instance;
        if (b == null) throw new IllegalStateException("Bridge not initialized");
        return b;
    }

    private String address() {
        return prefs.getString("address", DEFAULT_ADDRESS);
    }

    /**
     * Attempts to resume an existing session using the stored refresh token.
     *
     * @return {@code true} if the session was successfully resumed
     * @throws Exception on network failure or invalid refresh token
     */
    private boolean tryResume() throws Exception {
        String renewal = prefs.getString(KEY_RENEWAL, null);
        if (renewal == null || renewal.isBlank()) return false;
        JSONObject reply = exchange("POST", "/session/refresh",
                new JSONObject().put("refresh_token", renewal),
                false, 200, 401);
        // A 401 parses into an error body, so null alone is not a refusal.
        return reply != null && reply.has("access_token");
    }

    /**
     * Obtains a one-time game ticket and emits the login success to Unity.
     *
     * @throws Exception on network failure or missing ticket
     */
    private void finishLogin() throws Exception {
        cdn.clear();
        String server = address();
        JSONObject reply = exchangeAt(server, "POST", "/session/ticket", null, true, 201);
        String ticket = reply.getString("ticket");
        Object endpoint = reply.opt("cdn");
        cdn.update(server, endpoint instanceof String ? (String) endpoint : null);
        authCompleted = true;
        onLoginSuccess("local", ticket);
    }

    /**
     * Performs an HTTPS exchange against the local server.
     *
     * @param method   HTTP verb
     * @param path     request path, e.g. {@code /session}
     * @param body     JSON body or {@code null} for no body
     * @param auth     whether to attach the Bearer token
     * @param expected accepted status codes
     * @return parsed JSON response, or {@code null} for 204 or a refusal
     * @throws Exception on network failure, unexpected status, or oversized reply
     */
    private JSONObject exchange(String method, String path, JSONObject body,
                                boolean auth, int... expected) throws Exception {
        return exchangeAt(address(), method, path, body, auth, expected);
    }

    private JSONObject exchangeAt(String addr, String method, String path, JSONObject body,
                                  boolean auth, int... expected) throws Exception {
        URL url = new URL("https://" + addr + path);
        HttpsURLConnection http = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        http.setSSLSocketFactory(trust.forServer(url));
        try {
            http.setConnectTimeout(2500);
            http.setReadTimeout(3500);
            http.setInstanceFollowRedirects(false);
            http.setUseCaches(false);
            http.setRequestMethod(method);
            http.setRequestProperty("Connection", "close");
            if (auth) {
                String token = prefs.getString(KEY_ACCESS, null);
                if (token == null) throw new Exception("No session token");
                http.setRequestProperty("Authorization", "Bearer " + token);
            }
            if (body != null) {
                byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                http.setDoOutput(true);
                http.setRequestProperty("Content-Type", "application/json");
                http.setFixedLengthStreamingMode(payload.length);
                try (java.io.OutputStream os = http.getOutputStream()) {
                    os.write(payload);
                }
            }
            int status = http.getResponseCode();
            boolean match = false;
            for (int code : expected) {
                if (code == status) { match = true; break; }
            }
            if (!match) throw new Exception("Unexpected status " + status);
            if (status == 204) return null;
            InputStream stream = status >= 400 ? http.getErrorStream() : http.getInputStream();
            if (stream == null) return null;
            try (stream) {
                byte[] bytes = stream.readNBytes(8193);
                if (bytes.length > 8192) throw new Exception("Oversized response");
                JSONObject result = new JSONObject(new String(bytes, StandardCharsets.UTF_8));
                if (result.has("access_token")) {
                    prefs.edit().putString(KEY_ACCESS, result.getString("access_token")).apply();
                }
                if (result.has("refresh_token")) {
                    prefs.edit().putString(KEY_RENEWAL, result.getString("refresh_token")).apply();
                }
                return result;
            }
        } finally {
            http.disconnect();
        }
    }

    // ------------------------------------------------------------------
    //  Unity callbacks (mirror SDKService$3 / SDKService$4)
    // ------------------------------------------------------------------

    private void onLoginSuccess(String userId, String token) {
        main.post(() -> {
            if (loginReleased) {
                sendOnLogin(userId, token);
                return;
            }
            // Hold the callback so Unity shows its login forms first;
            // the doLogin request (or the safety timeout) releases it.
            holdUser = userId;
            holdToken = token;
            Log.i(TAG, "onLogin held until Unity doLogin");
            main.postDelayed(Bridge::releaseOnLogin, 30000);
        });
    }

    /**
     * Whether a game ticket was already obtained in this process.
     *
     * @return true after the first successful sign-in
     */
    public static boolean isAuthCompleted() {
        return authCompleted;
    }

    /**
     * Issues a fresh game ticket and delivers it immediately.
     *
     * <p>Used when Unity requests doLogin after the pre-login ticket aged
     * out: tickets are one-use and short-lived, so the login request gets
     * a new one instead of the stale pre-login ticket.
     */
    public static void reissue() {
        worker.execute(() -> {
            try {
                require().finishLogin();
            } catch (Exception e) {
                Log.w(TAG, "Ticket reissue failed", e);
            }
        });
    }

    /**
     * Releases a held {@code onLogin} callback.
     *
     * <p>Called when Unity requests {@code doLogin} from its login form,
     * so the forms stay visible until the player (or the lab safety
     * timeout) confirms the sign-in.
     */
    static void releaseOnLogin() {
        loginReleased = true;
        main.post(() -> {
            if (holdUser != null) {
                String userId = holdUser;
                String token = holdToken;
                holdUser = null;
                holdToken = null;
                sendOnLogin(userId, token);
            }
        });
    }

    private static void sendOnLogin(String userId, String token) {
        Log.i(TAG, "onLogin -> Unity");
        delivery.login(userId, token);
    }

    /**
     * Delivery of the sign-in outcomes to Unity.
     *
     * <p>The default mirrors {@code SDKService$3/$4} (direct
     * {@code UnitySendMessage}). The listener variant replaces it with the
     * stock callback objects handed over by the patched {@code initSDK},
     * so the Unity messages stay byte-identical without reimplementation.
     */
    public interface Delivery {
        void login(String userId, String token);
        void fail(int code, String message);
        void logout();
    }

    private static volatile Delivery delivery = new Delivery() {
        @Override public void login(String userId, String token) {
            UnityPlayer.UnitySendMessage("AndroidHelper", "onLogin", userId + "\t" + token);
        }
        @Override public void fail(int code, String message) {
            Log.w(TAG, "Login fail " + code + ": " + message);
        }
        @Override public void logout() {
            UnityPlayer.UnitySendMessage("AndroidHelper", "OnSDKLogout", "succeed");
        }
    };

    /**
     * Installs the outcome delivery used by the login flow.
     *
     * @param delivery listener-backed or direct delivery implementation
     */
    public static void setDelivery(Delivery delivery) {
        Bridge.delivery = delivery;
    }

    private void onLoginFail(int code, String message) {
        main.post(() -> delivery.fail(code, message));
    }

    private void onLogoutSuccess() {
        main.post(delivery::logout);
    }

    private void onLogoutFail() {
        main.post(() -> Log.w(TAG, "Logout failed"));
    }
}

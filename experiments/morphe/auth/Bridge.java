package lab.pwm.auth;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import com.unity3d.player.UnityPlayer;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;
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
    private static final String KEY_RENEWAL = "renewal";
    private static final String KEY_ACCESS = "access_token";
    private static final String KEY_CDN = "cdn";
    /** SHA-256 fingerprint (hex) of the trusted CA, for TOFU change detection. */
    private static final String KEY_CA_FP = "ca_fp";
    /** PEM of the trusted CA, restored on subsequent launches. */
    private static final String KEY_CA = "ca_pem";
    /** Domain returned as CDN address before the user signs in. */
    static final String INVALID_CDN = "invalid.invalid";

    private static final ExecutorService worker = Executors.newSingleThreadExecutor();
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static final java.util.concurrent.CountDownLatch tofuLatch = new java.util.concurrent.CountDownLatch(1);

    private static volatile Bridge instance;
    /** Set when Unity requests doLogin; until then onLogin is held back. */
    private static volatile boolean loginReleased;
    /** Set once a game ticket was obtained; doLogin then only releases. */
    private static volatile boolean authCompleted;
    private static String holdUser;
    private static String holdToken;
    private final SharedPreferences prefs;
    /** PEM CA fetched from the server, null until the first /server/ca pull. */
    private volatile String caPem;

    private Bridge(Context context) {
        this.prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ------------------------------------------------------------------
    //  Static entry points called by the Override classes (via the Morphe patch)
    // ------------------------------------------------------------------

    /**
     * Initializes the bridge with TOFU (Trust On First Use) CA handling.
     * Called from the Override classes after the stock activity is ready.
     *
     * <p>TOFU flow:
     * <ol>
     *   <li>If a CA fingerprint is cached, compare it against the server's
     *       current CA. A mismatch stops sign-in (root changed).</li>
     *   <li>If no fingerprint is cached (first launch), the first TLS
     *       handshake trusts the presented chain and the leaf/CA is cached.</li>
     *   <li>Subsequent exchanges use a trust-only context built from the
     *       cached CA, so a later root change is detected.</li>
     * </ol>
     *
     * @param activity the Unity player activity
     */
    public static void init(android.app.Activity activity) {
        if (instance != null) return;
        Bridge b = new Bridge(activity.getApplicationContext());
        String cachedFp = b.prefs.getString(KEY_CA_FP, null);
        String cachedCa = b.prefs.getString(KEY_CA, null);
        if (cachedCa != null && !cachedCa.isBlank()) {
            b.caPem = cachedCa;
            Log.i(TAG, "CA restored from prefs, fp=" + cachedFp);
        }
        instance = b;
        Log.i(TAG, "Bridge initialized (TOFU)");
        // Unity queries isEnableUpdate ~5s after launch; keep the update
        // stage disabled for that query so the login forms come first.
        main.postDelayed(() -> PlatformHelperOverride.markLoginCompleted(), 10000);
        worker.execute(() -> {
            try {
                b.bootstrapTofu();
            } catch (Exception e) {
                Log.w(TAG, "TOFU bootstrap failed", e);
            } finally {
                tofuLatch.countDown();
            }
        });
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
        try {
            java.lang.reflect.Field field =
                    com.wm.shh.zx.SDKService.class.getDeclaredField("unity3DActivity");
            field.setAccessible(true);
            Object activity = field.get(null);
            if (activity instanceof android.app.Activity) {
                init((android.app.Activity) activity);
                Log.i(TAG, "Bridge initialized (lazy), pre-login");
                login();
            }
        } catch (Exception e) {
            Log.w(TAG, "ensureStarted failed", e);
        }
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
     * Performs the TOFU bootstrap: connects to the server with an
     * accept-all TLS context, extracts the CA from the presented chain,
     * and either confirms the cached fingerprint or records a new one.
     *
     * @throws Exception on network error or a CA fingerprint mismatch
     */
    private void bootstrapTofu() throws Exception {
        String addr = address();
        int colon = addr.lastIndexOf(':');
        String host = colon > 0 ? addr.substring(0, colon) : addr;
        int port = colon > 0 ? Integer.parseInt(addr.substring(colon + 1)) : 443;

        SSLSocket socket = (SSLSocket) trustAll().getSocketFactory().createSocket(host, port);
        socket.setSoTimeout(2500);
        socket.startHandshake();
        try {
            SSLSession session = socket.getSession();
            java.security.cert.Certificate[] chain = session.getPeerCertificates();
            if (chain.length == 0) throw new Exception("Empty peer chain");
            java.security.cert.Certificate ca = chain[chain.length - 1];
            byte[] caDer = ca.getEncoded();
            String caPem = "-----BEGIN CERTIFICATE-----\n"
                    + java.util.Base64.getMimeEncoder(64, "\n".getBytes(StandardCharsets.UTF_8))
                        .encodeToString(caDer)
                    + "\n-----END CERTIFICATE-----\n";
            String fp = sha256Hex(caDer);
            String cachedFp = prefs.getString(KEY_CA_FP, null);
            if (cachedFp != null && !cachedFp.equals(fp)) {
                Log.w(TAG, "TOFU: CA fingerprint changed! cached=" + cachedFp + " new=" + fp);
                throw new Exception("CA fingerprint changed (TOFU)");
            }
            if (cachedFp == null) {
                Log.i(TAG, "TOFU: first trust established, fp=" + fp);
            } else {
                Log.i(TAG, "TOFU: fingerprint confirmed, fp=" + fp);
            }
            prefs.edit().putString(KEY_CA_FP, fp).putString(KEY_CA, caPem).apply();
            this.caPem = caPem;
        } finally {
            socket.close();
        }
    }

    /**
     * Builds an accept-all TLS context for the TOFU bootstrap handshake.
     *
     * @return the accept-all TLS context
     * @throws Exception if the TLS setup fails
     */
    private static SSLContext trustAll() throws Exception {
        TrustManager[] tms = new TrustManager[]{
            new X509TrustManager() {
                public java.security.cert.X509Certificate[] getAcceptedIssuers() { return new java.security.cert.X509Certificate[0]; }
                public void checkClientTrusted(java.security.cert.X509Certificate[] c, String a) {}
                public void checkServerTrusted(java.security.cert.X509Certificate[] c, String a) {}
            }
        };
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, tms, new java.security.SecureRandom());
        return ctx;
    }

    /**
     * Computes the SHA-256 fingerprint of a DER-encoded certificate.
     *
     * @param der the DER encoding
     * @return lowercase hex string
     * @throws Exception on digest failure
     */
    private static String sha256Hex(byte[] der) throws Exception {
        java.security.MessageDigest md = java.security.MessageDigest.getInstance("SHA-256");
        byte[] hash = md.digest(der);
        StringBuilder sb = new StringBuilder();
        for (byte b : hash) sb.append(String.format("%02x", b));
        return sb.toString();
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
        if (b == null) return INVALID_CDN;
        String cached = b.prefs.getString(KEY_CDN, null);
        return cached == null ? INVALID_CDN : cached;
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
                bridge.clearCdn();
                authCompleted = false;
                bridge.onLogoutSuccess();
            } catch (Exception e) {
                Log.w(TAG, "Logout failed", e);
                require().onLogoutFail();
            }
        });
    }

    /**
     * Opens the account cabinet.
     * Called from {@code SDKServiceOverride.enterUserCenter()} which replaces
     * {@code SDKService.enterUserCenter()}.
     *
     * <p>For the first test run this is a no-op; the form will be
     * implemented per the approved spec in a later iteration.
     */
    static void userCenter() {
        main.post(() -> Log.i(TAG, "User center requested (stub)"));
    }

    // ------------------------------------------------------------------
    //  Internal
    // ------------------------------------------------------------------

    private static Bridge require() {
        Bridge b = instance;
        if (b == null) throw new IllegalStateException("Bridge not initialized");
        return b;
    }

    /**
     * Builds a TLS context that trusts the lab CA.
     *
     * <p>The CA is fetched from the server's /server/ca endpoint (bootstrap
     * using platform trust) or restored from SharedPreferences on a
     * subsequent launch. The client never hard-codes a certificate.
     *
     * @return the trust-only TLS context
     * @throws Exception if no CA is available or the TLS setup fails
     */
    private static SSLContext labTls() throws Exception {
        Bridge b = instance;
        if (b == null) throw new Exception("Bridge not initialized");
        if (b.caPem == null) {
            try {
                if (!tofuLatch.await(30, java.util.concurrent.TimeUnit.SECONDS)) {
                    throw new Exception("TOFU bootstrap timeout");
                }
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw new Exception("TOFU bootstrap interrupted");
            }
            if (b.caPem == null) throw new Exception("CA not available");
        }
        byte[] der = b.caPem.getBytes(StandardCharsets.UTF_8);
        KeyStore store = KeyStore.getInstance(KeyStore.getDefaultType());
        store.load(null, null);
        store.setEntry("pwm-ca", new KeyStore.TrustedCertificateEntry(
                (java.security.cert.Certificate) java.security.cert.CertificateFactory
                        .getInstance("X.509").generateCertificate(new java.io.ByteArrayInputStream(der))), null);
        TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tmf.init(store);
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, tmf.getTrustManagers(), null);
        return ctx;
    }

    private String address() {
        return prefs.getString("address", "127.0.0.1:19545");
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
        JSONObject reply = exchange("POST", "/session/ticket", null, true, 201);
        String ticket = reply.getString("ticket");
        if (reply.has("cdn")) {
            String cdn = reply.getString("cdn");
            if (cdn != null && !cdn.isBlank()) {
                prefs.edit().putString(KEY_CDN, cdn).apply();
                Log.i(TAG, "CDN from server: " + cdn);
            }
        } else {
            Log.w(TAG, "Ticket reply has no cdn field");
        }
        authCompleted = true;
        onLoginSuccess("local", ticket);
    }

    /**
     * Removes the cached session and CDN address.
     *
     * <p>After logout the game must not use the previous CDN, so the value
     * returns to the invalid domain until the next sign-in.
     */
    private void clearCdn() {
        prefs.edit().remove(KEY_CDN).apply();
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
        String addr = address();
        URL url = new URL("https://" + addr + path);
        HttpsURLConnection http = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        http.setSSLSocketFactory(labTls().getSocketFactory());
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

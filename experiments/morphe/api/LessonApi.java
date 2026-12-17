package lab.pwm.dialog;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSocketFactory;
import org.json.JSONObject;

/** Fixed loopback contract for the two disposable server fixtures. No user-supplied values. */
final class LessonApi {
    static final String ADDRESS = "127.0.0.1:19545";
    private final SSLSocketFactory sockets;
    private String challenge;
    private String access;
    private String refresh;
    private boolean remember;
    private int status;

    LessonApi() {
        this(null);
    }

    LessonApi(SSLSocketFactory sockets) {
        this.sockets = sockets;
    }

    LessonApi withoutSession() {
        return new LessonApi(sockets);
    }

    private JSONObject exchange(String method, String path, JSONObject body, boolean authorized, int... expected)
            throws Exception {
        URL url = new URL("https://" + ADDRESS + path);
        HttpsURLConnection http = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        try {
            if (sockets != null) http.setSSLSocketFactory(sockets);
            http.setConnectTimeout(2500);
            http.setReadTimeout(3500);
            http.setInstanceFollowRedirects(false);
            http.setUseCaches(false);
            http.setRequestMethod(method);
            http.setRequestProperty("Connection", "close");
            if (authorized) {
                if (access == null) throw new AssertionError("Session required");
                http.setRequestProperty("Authorization", "Bearer " + access);
            }
            if (body != null) {
                byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                http.setDoOutput(true);
                http.setRequestProperty("Content-Type", "application/json");
                http.setFixedLengthStreamingMode(payload.length);
                try (OutputStream stream = http.getOutputStream()) {
                    stream.write(payload);
                }
            }
            status = http.getResponseCode();
            if (java.util.Arrays.stream(expected).noneMatch(code -> code == status)) {
                throw new java.io.IOException("Unexpected HTTP status");
            }
            if (status == 204) return null;
            try (InputStream stream = status >= 400 ? http.getErrorStream() : http.getInputStream()) {
                byte[] bytes = stream.readNBytes(8193);
                if (bytes.length > 8192) throw new AssertionError("Oversized response");
                return new JSONObject(new String(bytes, StandardCharsets.UTF_8));
            }
        } finally {
            http.disconnect();
        }
    }

    private static String text(JSONObject body, String key) throws Exception {
        Object value = body.get(key);
        if (!(value instanceof String string) || string.isBlank()) throw new AssertionError("Missing field");
        return string;
    }

    private static void expires(JSONObject body) throws Exception {
        if (body.getLong("expires_in") <= 0) throw new AssertionError("Invalid lifetime");
    }

    private void replace(JSONObject body) throws Exception {
        expires(body);
        String nextAccess = text(body, "access_token");
        if (remember != body.has("refresh_token")) throw new AssertionError("Unexpected persistence");
        String nextRefresh = remember ? text(body, "refresh_token") : null;
        if (nextAccess.equals(access) || nextAccess.equals(nextRefresh) || (remember && nextRefresh.equals(refresh))) {
            throw new AssertionError("Expected distinct rotated values");
        }
        access = nextAccess;
        refresh = nextRefresh;
        challenge = null;
    }

    String serverName() throws Exception {
        return text(exchange("GET", "/server", null, false, 200), "server_name");
    }

    boolean login(boolean remember, boolean invalid) throws Exception {
        this.remember = remember;
        JSONObject fixture = new JSONObject().put("account_id", "lesson")
                .put("password", invalid ? "incorrect-lab-example" : "only-a-lab-example").put("remember", remember);
        JSONObject result = exchange("POST", "/session", fixture, false, invalid ? new int[]{401} : new int[]{201, 202});
        if (invalid) {
            reject(result, "invalid_credentials");
        } else if (status == 202) {
            expires(result);
            if (result.has("access_token") || result.has("refresh_token")) throw new AssertionError("Premature session");
            challenge = text(result, "challenge_id");
        } else replace(result);
        return challenge != null;
    }

    enum Sample { FIRST, SECOND, INVALID }

    void code(Sample sample) throws Exception {
        if (confirmCode(sample) != (sample != Sample.INVALID)) throw new AssertionError("Unexpected code result");
    }

    boolean confirmCode(Sample sample) throws Exception {
        boolean invalid = sample == Sample.INVALID;
        if (challenge == null) throw new AssertionError("Challenge required");
        String example = switch (sample) {
            case FIRST -> "287082";
            case SECOND -> "359152";
            case INVALID -> "000000";
        };
        JSONObject fixture = new JSONObject().put("challenge_id", challenge).put("code", example);
        JSONObject result = exchange("POST", "/session/totp", fixture, false, invalid ? new int[]{401} : new int[]{401, 201});
        if (status == 401) {
            reject(result, "invalid_code");
            return false;
        }
        replace(result);
        return true;
    }

    private static void reject(JSONObject body, String error) throws Exception {
        if (!error.equals(text(body, "error")) || body.has("access_token") || body.has("refresh_token")) {
            throw new AssertionError("Expected refusal");
        }
    }

    boolean signedIn() {
        return access != null && (!remember || refresh != null) && challenge == null;
    }

    String renewal() {
        return refresh;
    }

    boolean resume(String previous) throws Exception {
        if (previous == null || previous.isBlank()) throw new AssertionError("No entry to resume");
        JSONObject request = new JSONObject().put("refresh_token", previous);
        JSONObject response = exchange("POST", "/session/refresh", request, false, 200, 401);
        if (status == 401) {
            reject(response, "invalid_refresh");
            return false;
        }
        remember = true;
        refresh = previous;
        replace(response);
        return true;
    }

    /** Only the explicit server refusal permits a single user-initiated retry. */
    static final class SessionRequired extends Exception {}

    private JSONObject authorized(String method, String path, int success) throws Exception {
        JSONObject reply = exchange(method, path, null, true, success, 401);
        if (status == 401) {
            reject(reply, "session_required");
            throw new SessionRequired();
        }
        return reply;
    }

    String ticket() throws Exception {
        JSONObject reply = authorized("POST", "/session/ticket", 201);
        expires(reply);
        return text(reply, "ticket");
    }

    void logout() throws Exception {
        authorized("DELETE", "/session", 204);
        access = null;
        refresh = null;
        challenge = null;
    }
}

package lab.pwm.dialog;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Fixed loopback contract for the two disposable server fixtures. No user-supplied values. */
final class LessonApi {
    static final String ADDRESS = "127.0.0.1:19545";
    private String challenge;
    private String access;
    private String refresh;

    private JSONObject exchange(String method, String path, JSONObject body, boolean authorized, int expected)
            throws Exception {
        URL url = new URL("https://" + ADDRESS + path);
        HttpsURLConnection http = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
        try {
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
            int status = http.getResponseCode();
            if (status != expected) throw new AssertionError("Unexpected HTTP status " + status);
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
        String nextRefresh = text(body, "refresh_token");
        if (nextRefresh.equals(refresh) || nextAccess.equals(access) || nextRefresh.equals(nextAccess)) {
            throw new AssertionError("Expected distinct rotated values");
        }
        access = nextAccess;
        refresh = nextRefresh;
        challenge = null;
    }

    String serverName() throws Exception {
        return text(exchange("GET", "/server", null, false, 200), "server_name");
    }

    void login(boolean totp, boolean invalid) throws Exception {
        JSONObject fixture = new JSONObject().put("account_id", "lesson")
                .put("password", invalid ? "incorrect-lab-example" : "only-a-lab-example").put("remember", true);
        JSONObject result = exchange("POST", "/session", fixture, false, invalid ? 401 : totp ? 202 : 201);
        if (invalid) {
            reject(result, "invalid_credentials");
        } else if (totp) {
            expires(result);
            if (result.has("access_token") || result.has("refresh_token")) throw new AssertionError("Premature session");
            challenge = text(result, "challenge_id");
        } else replace(result);
    }

    void code(boolean invalid) throws Exception {
        if (challenge == null) throw new AssertionError("Challenge required");
        JSONObject fixture = new JSONObject().put("challenge_id", challenge).put("code", invalid ? "000000" : "287082");
        JSONObject result = exchange("POST", "/session/totp", fixture, false, invalid ? 401 : 201);
        if (invalid) reject(result, "invalid_code");
        else replace(result);
    }

    private static void reject(JSONObject body, String error) throws Exception {
        if (!error.equals(text(body, "error")) || body.has("access_token") || body.has("refresh_token")) {
            throw new AssertionError("Expected refusal");
        }
    }

    boolean signedIn() {
        return access != null && refresh != null && challenge == null;
    }

    void resume() throws Exception {
        if (!signedIn()) throw new AssertionError("No entry to resume");
        JSONObject request = new JSONObject().put("refresh_token", refresh);
        replace(exchange("POST", "/session/refresh", request, false, 200));
    }

    void ticket() throws Exception {
        JSONObject reply = exchange("POST", "/session/ticket", null, true, 201);
        expires(reply);
        text(reply, "ticket");
    }

    void logout() throws Exception {
        exchange("DELETE", "/session", null, true, 204);
        access = null;
        refresh = null;
        challenge = null;
    }
}

package lab.pwm.trust;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.util.Base64;
import android.util.Log;
import android.widget.TextView;
import java.io.ByteArrayInputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLHandshakeException;

/** Exercise first contact with a loopback CDN without a packaged trust anchor. */
public final class CdnTrustActivity extends Activity {
    private static final String ORIGIN = "https://127.0.0.1:19544";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private TextView status;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        status = new TextView(this);
        setContentView(status);
        worker.execute(this::start);
    }

    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }

    private void start() {
        try {
            String encoded = getPreferences(MODE_PRIVATE).getString(ORIGIN, null);
            if (encoded != null) {
                var bytes = new ByteArrayInputStream(Base64.decode(encoded, Base64.NO_WRAP));
                var root = (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(bytes);
                fetch(root, false);
                return;
            }
            PeerTrust observer = new PeerTrust(null);
            try (var socket = (javax.net.ssl.SSLSocket) observer.factory().createSocket()) {
                socket.connect(new java.net.InetSocketAddress("127.0.0.1", 19544), 3000);
                socket.setSoTimeout(3000);
                socket.startHandshake();
                report("Unexpected public trust in private fixture");
            } catch (SSLHandshakeException failure) {
                X509Certificate candidate = observer.loopbackCandidate(failure);
                byte[] hash = MessageDigest.getInstance("SHA-256").digest(candidate.getEncoded());
                StringBuilder hex = new StringBuilder();
                for (byte value : hash) hex.append(String.format("%02X", value));
                runOnUiThread(() -> confirm(candidate, hex.toString()));
            }
        } catch (Exception error) {
            report("Discovery rejected: " + error.getClass().getSimpleName());
        }
    }

    private void confirm(X509Certificate root, String fingerprint) {
        if (isFinishing() || isDestroyed()) return;
        new AlertDialog.Builder(this)
                .setTitle("Проверка сертификата")
                .setMessage(ORIGIN + "\nСверьте SHA-256 с владельцем сервера\n" + fingerprint)
                .setNegativeButton("Отмена", (dialog, id) -> report("Cancelled"))
                .setPositiveButton("Доверять", (dialog, id) -> worker.execute(() -> fetch(root, true)))
                .show();
        Log.i("CdnTrust", "Awaiting confirmation");
    }

    private void fetch(X509Certificate root, boolean remember) {
        try {
            root.checkValidity();
            var connection = (HttpsURLConnection) new URL(ORIGIN + "/check.txt").openConnection();
            connection.setSSLSocketFactory(new PeerTrust(root).factory());
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(3000);
            connection.setReadTimeout(3000);
            try {
                if (connection.getResponseCode() != 200) throw new java.io.IOException();
                try (var input = connection.getInputStream()) {
                    String content = new String(input.readNBytes(8), StandardCharsets.UTF_8);
                    if (!"cdn-ok\n".equals(content)) throw new java.io.IOException();
                }
            } finally {
                connection.disconnect();
            }
            if (remember) {
                String encoded = Base64.encodeToString(root.getEncoded(), Base64.NO_WRAP);
                if (!getPreferences(MODE_PRIVATE).edit().putString(ORIGIN, encoded).commit()) {
                    throw new java.io.IOException();
                }
            }
            report(remember ? "Confirmed HTTPS 200" : "Restored HTTPS 200");
        } catch (Exception error) {
            report("Rejected: " + error.getClass().getSimpleName());
        }
    }

    private void report(String text) {
        Log.i("CdnTrust", text);
        runOnUiThread(() -> status.setText(text));
    }
}

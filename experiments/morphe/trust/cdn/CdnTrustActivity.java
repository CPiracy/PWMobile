package lab.pwm.trust;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;

/** Exercise the shared Android trust policy against a single loopback CDN. */
public final class CdnTrustActivity extends Activity {
    private TextView status;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        status = new TextView(this);
        setContentView(status);
        ServerTrust trust = new ServerTrust(this);
        new Thread(() -> fetch(trust)).start();
    }

    private void fetch(ServerTrust trust) {
        try {
            if (getIntent().getBooleanExtra("relay", false)) {
                URL origin = new URL("https://127.0.0.1:19544");
                CdnRelayTest.run(origin, trust.forServer(origin));
                report("Relay checks passed");
                return;
            }
            URL url = new URL("https://127.0.0.1:19544/check.txt");
            var connection = (HttpsURLConnection) url.openConnection();
            connection.setSSLSocketFactory(trust.forServer(url));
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
            report("HTTPS 200");
        } catch (Exception error) {
            report("Rejected: " + error.getClass().getSimpleName());
            Log.i("CdnTrust", "At " + error.getStackTrace()[0]);
        }
    }

    private void report(String text) {
        Log.i("CdnTrust", text);
        runOnUiThread(() -> status.setText(text));
    }
}

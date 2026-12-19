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
    private final CdnStartup startup = new CdnStartup();

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        status = new TextView(this);
        setContentView(status);
        ServerTrust trust = new ServerTrust(this);
        new Thread(() -> fetch(trust)).start();
    }

    @Override public void onDestroy() {
        startup.close();
        super.onDestroy();
    }

    private void exerciseStartup(ServerTrust trust) throws Exception {
        URL origin = new URL("https://127.0.0.1:19544");
        var tls = trust.forServer(origin);
        startup.authenticated(origin, tls);
        CdnStartupTest.blocked(startup);
        runOnUiThread(() -> {
            if (isFinishing() || isDestroyed()) return;
            new android.app.AlertDialog.Builder(this)
                    .setTitle("Проверка загрузки ресурсов")
                    .setMessage("Тестовый сигнал входа получен. Загрузка ждёт закрытия формы.")
                    .setNegativeButton("Отмена", (dialog, id) -> {
                        startup.close();
                        report("Startup cancelled");
                    })
                    .setPositiveButton("Продолжить", (dialog, id) -> {
                        dialog.dismiss();
                        new Thread(() -> {
                            try {
                                CdnStartupTest.blocked(startup);
                                startup.formsFinished();
                                CdnStartupTest.ready(startup);
                                startup.close();
                                CdnStartupTest.blocked(startup);
                                CdnStartupTest.run(origin, tls);
                                report("Startup checks passed");
                            } catch (Exception failure) {
                                startup.close();
                                report("Startup rejected: " + failure.getClass().getSimpleName());
                            }
                        }).start();
                    })
                    .setOnCancelListener(dialog -> startup.close())
                    .show();
            report("Waiting for form completion");
        });
    }

    private void fetch(ServerTrust trust) {
        try {
            if (getIntent().getBooleanExtra("startup", false)) {
                exerciseStartup(trust);
                return;
            }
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

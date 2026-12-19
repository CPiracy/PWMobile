package lab.pwm.trust;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.os.Looper;
import android.util.Base64;
import java.io.ByteArrayInputStream;
import java.lang.ref.WeakReference;
import java.net.InetSocketAddress;
import java.net.URL;
import java.security.MessageDigest;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.concurrent.CompletableFuture;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** One confirmed HTTPS origin. Run on a worker before sending application data. */
public final class ServerTrust {
    private final SharedPreferences preferences;
    private volatile WeakReference<Activity> activity;
    private String activeOrigin;
    private SSLSocketFactory activeFactory;

    public ServerTrust(Activity owner) {
        preferences = owner.getSharedPreferences("pwm-confirmed-trust", Activity.MODE_PRIVATE);
        attach(owner);
    }

    public void attach(Activity owner) {
        activity = new WeakReference<>(owner);
    }

    /** Return a verified factory for this origin without changing process-wide trust. */
    public synchronized SSLSocketFactory forServer(URL url) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) throw new IllegalStateException("TLS on UI thread");
        if (!"https".equals(url.getProtocol()) || url.getHost().isEmpty() || url.getUserInfo() != null) {
            throw new SSLPeerUnverifiedException("Expected an HTTPS server");
        }
        int port = url.getPort() < 0 ? 443 : url.getPort();
        String origin = "https://" + url.getHost() + ":" + port;
        if (origin.equals(activeOrigin)) return activeFactory;
        String saved = preferences.getString("origin", null);
        if (saved != null && !origin.equals(saved)) {
            throw new SSLPeerUnverifiedException("Server change requires a separate confirmation");
        }
        if (saved != null) {
            byte[] der = Base64.decode(preferences.getString("root", ""), Base64.NO_WRAP);
            var input = new ByteArrayInputStream(der);
            var root = (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(input);
            root.checkValidity();
            activeFactory = new PeerTrust(root).factory();
        } else {
            PeerTrust observer = new PeerTrust(null);
            try {
                verify(url.getHost(), port, observer.factory());
                activeFactory = observer.factory();
            } catch (SSLHandshakeException failure) {
                X509Certificate root = observer.candidate(failure);
                SSLSocketFactory proposed = new PeerTrust(root).factory();
                verify(url.getHost(), port, proposed);
                byte[] der = root.getEncoded();
                if (!confirm(origin, der)) throw new SSLPeerUnverifiedException("Trust cancelled");
                if (!preferences.edit().putString("origin", origin)
                        .putString("root", Base64.encodeToString(der, Base64.NO_WRAP)).commit()) {
                    throw new java.io.IOException("Cannot save confirmed trust");
                }
                activeFactory = proposed;
            }
        }
        activeOrigin = origin;
        return activeFactory;
    }

    private static void verify(String host, int port, SSLSocketFactory factory) throws Exception {
        try (SSLSocket socket = (SSLSocket) factory.createSocket()) {
            socket.connect(new InetSocketAddress(host, port), 3000);
            socket.setSoTimeout(3000);
            socket.startHandshake();
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(host, socket.getSession())) {
                throw new SSLPeerUnverifiedException("Server name mismatch");
            }
        }
    }

    private boolean confirm(String origin, byte[] der) throws Exception {
        Activity owner = activity.get();
        if (owner == null) return false;
        StringBuilder hex = new StringBuilder();
        for (byte value : MessageDigest.getInstance("SHA-256").digest(der)) {
            hex.append(String.format("%02X", value));
        }
        CompletableFuture<Boolean> decision = new CompletableFuture<>();
        owner.runOnUiThread(() -> {
            if (owner.isFinishing() || owner.isDestroyed()) {
                decision.complete(false);
                return;
            }
            AlertDialog dialog = new AlertDialog.Builder(owner)
                    .setTitle("Проверка сертификата")
                    .setMessage(origin + "\nСверьте SHA-256 с владельцем сервера\n" + hex)
                    .setNegativeButton("Отмена", (d, id) -> decision.complete(false))
                    .setPositiveButton("Доверять", (d, id) -> decision.complete(true))
                    .create();
            var decor = owner.getWindow().getDecorView();
            var listener = new android.view.View.OnAttachStateChangeListener() {
                @Override public void onViewAttachedToWindow(android.view.View view) {}
                @Override public void onViewDetachedFromWindow(android.view.View view) {
                    decision.complete(false);
                    dialog.dismiss();
                }
            };
            decor.addOnAttachStateChangeListener(listener);
            dialog.setOnDismissListener(d -> {
                decor.removeOnAttachStateChangeListener(listener);
                decision.complete(false);
            });
            dialog.show();
        });
        return decision.get();
    }
}

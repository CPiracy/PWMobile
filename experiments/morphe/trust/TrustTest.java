package lab.pwm.trust;

import android.app.Instrumentation;
import android.os.Bundle;
import java.io.InputStream;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;
import org.json.JSONObject;

/** Exercise the two public API routes using only disposable certificates and loopback. */
public final class TrustTest extends Instrumentation {
    private final StringBuilder trace = new StringBuilder();
    private LocalServer server;
    private int cases;
    private final Map<String, X509Certificate> history = new HashMap<>();
    private X509Certificate systemFixture;

    /** Observe the peer chain while leaving every verification decision to Android. */
    static final class Observer implements X509TrustManager {
        final X509TrustManager delegate;
        X509Certificate[] chain;
        String authType;

        Observer(X509Certificate anchor) throws Exception {
            KeyStore store = null;
            if (anchor != null) {
                store = KeyStore.getInstance(KeyStore.getDefaultType());
                store.load(null, null);
                store.setCertificateEntry("fixture", anchor);
            }
            TrustManagerFactory factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            factory.init(store);
            delegate = (X509TrustManager) factory.getTrustManagers()[0];
        }

        @Override public void checkClientTrusted(X509Certificate[] peer, String type) throws CertificateException {
            delegate.checkClientTrusted(peer, type);
        }

        @Override public X509Certificate[] getAcceptedIssuers() {
            return delegate.getAcceptedIssuers();
        }

        @Override public void checkServerTrusted(X509Certificate[] peer, String type) throws CertificateException {
            chain = peer.clone();
            authType = type;
            delegate.checkServerTrusted(peer, type);
        }
    }

    private X509Certificate reference(String id) throws Exception {
        try (InputStream stream = getTargetContext().getAssets().open(id + ".pem")) {
            return (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(stream);
        }
    }

    private boolean matches(X509Certificate candidate, String id) throws Exception {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        return MessageDigest.isEqual(sha.digest(candidate.getEncoded()), sha.digest(reference(id).getEncoded()));
    }

    private void report(String id, X509Certificate candidate) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(candidate.getEncoded());
        trace.append("Root ").append(id).append(" SHA-256 ")
                .append(HexFormat.ofDelimiter(":").withUpperCase().formatHex(digest)).append('\n');
    }

    private String fetch(String path, Observer observer) throws Exception {
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{observer}, null);
        HttpsURLConnection http = (HttpsURLConnection) new URL(server.origin + path).openConnection(Proxy.NO_PROXY);
        http.setSSLSocketFactory(context.getSocketFactory());
        http.setConnectTimeout(5000);
        http.setReadTimeout(5000);
        http.setInstanceFollowRedirects(false);
        try {
            int status = http.getResponseCode();
            if (status != 200) return Integer.toString(status);
            try (InputStream response = http.getInputStream()) {
                if (path.equals("/server/ca")) {
                    X509Certificate cert = (X509Certificate) CertificateFactory.getInstance("X.509")
                            .generateCertificate(response);
                    if (!matches(cert, "a")) throw new AssertionError("Unexpected PEM");
                } else {
                    JSONObject body = new JSONObject(new String(response.readAllBytes(), StandardCharsets.UTF_8));
                    if (body.length() != 1 || !"Offline Lab".equals(body.getString("server_name"))) {
                        return "missing server name";
                    }
                }
            }
            return "200";
        } catch (SSLException error) {
            return error.getClass().getSimpleName();
        } finally {
            http.disconnect();
        }
    }

    private X509Certificate probe(String fixture, X509Certificate anchor, String path,
                                  int status, String expected, int size) throws Exception {
        Observer observer = new Observer(anchor);
        FutureTask<String> serving = new FutureTask<>(() -> server.serve(fixture, status));
        new Thread(serving).start();
        String actual = fetch(path, observer);
        String received = serving.get(8, TimeUnit.SECONDS);
        int count = observer.chain == null ? 0 : observer.chain.length;
        String line = fixture + " " + path + " chain=" + count + " HTTP=" + received + " result=" + actual;
        trace.append(line).append('\n');
        String expectedPath = expected.startsWith("SSL") ? null : path;
        if (!expected.equals(actual) || count != size || !Objects.equals(received, expectedPath)) {
            throw new AssertionError(line);
        }
        if (actual.equals("200") && path.equals("/server")) {
            history.put(server.origin, Objects.equals(anchor, systemFixture) ? null : anchor);
        }
        cases++;
        X509Certificate last = observer.chain[count - 1];
        if (last.getBasicConstraints() < 0 || !last.getSubjectX500Principal().equals(last.getIssuerX500Principal())) {
            return null;
        }
        last.checkValidity();
        last.verify(last.getPublicKey());
        return last;
    }

    private X509Certificate check(String fixture, X509Certificate anchor, String result, int size) throws Exception {
        return probe(fixture, anchor, "/server", 200, result, size);
    }

    private void runCases() throws Exception {
        String rejected = "SSLHandshakeException";
        systemFixture = reference("c");
        X509Certificate a = check("first", null, rejected, 2);
        if (a == null || !matches(a, "a") || matches(a, "b")) throw new AssertionError("Check A fingerprint");
        report("A", a);
        probe("first", null, "/server/ca", 200, rejected, 2);
        check("first", a, "200", 2);
        probe("first", a, "/server/ca", 200, "200", 2);
        probe("first", a, "/server", 302, "302", 2);
        check("renewed", a, "200", 2);
        check("expired", a, rejected, 2);
        check("mismatch", a, "SSLPeerUnverifiedException", 2);
        if (check("missingRoot", null, rejected, 1) != null) throw new AssertionError("Leaf is not a CA");
        check("missingRoot", a, "200", 1);
        if (check("intermediateOnly", null, rejected, 2) != null) throw new AssertionError("Intermediate is not root");
        check("intermediateOnly", a, "200", 2);
        check("missingIntermediate", a, rejected, 1);
        check("fullChain", a, "200", 3);
        X509Certificate b = check("second", a, rejected, 2);
        if (b == null || !matches(b, "b") || matches(b, "a")) throw new AssertionError("Check B fingerprint");
        report("B", b);
        check("first", a, "200", 2);
        check("second", b, "200", 2);
        check("first", b, rejected, 2);
        check("second", null, rejected, 2);
        verifyAddressIsolation(a, b);
    }

    /** Treat C as a stand-in for a pretrusted authority without changing Android trust. */
    private void verifyAddressIsolation(X509Certificate a, X509Certificate b) throws Exception {
        LocalServer primary = server;
        try (LocalServer other = new LocalServer(getTargetContext().getAssets())) {
            server = other;
            if (history.containsKey(other.origin)) throw new AssertionError("Port inherited trust");
            check("first", null, "SSLHandshakeException", 2);
            check("first", a, "200", 2);
            server = primary;
            probe("systemTest", systemFixture, "/server", 302, "302", 2);
            probe("systemTest", systemFixture, "/server", 503, "503", 2);
            check("missingName", systemFixture, "missing server name", 2);
            if (!b.equals(history.get(primary.origin))) throw new AssertionError("Lost B on unsuccessful response");
            check("systemTest", systemFixture, "200", 2);
            check("systemRenewed", systemFixture, "200", 2);
            if (!history.containsKey(primary.origin) || history.get(primary.origin) != null) {
                throw new AssertionError("Keep the address only after transition to system trust");
            }
            if (!a.equals(history.get(other.origin))) throw new AssertionError("Other address changed");
            X509Certificate candidate = check("second", systemFixture, "SSLHandshakeException", 2);
            if (!b.equals(candidate) || history.get(primary.origin) != null) {
                throw new AssertionError("Require new confirmation on return to a private CA");
            }
            check("second", candidate, "200", 2);
            server = other;
            check("renewed", history.get(other.origin), "200", 2);
        } finally {
            server = primary;
        }
    }

    /** Exercise the point before a new private root may be shown to the user. */
    private void verifyFirstContact() throws Exception {
        try (LabTransport client = new LabTransport(getTargetContext().getAssets())) {
            for (String fixture : new String[]{"second", "mismatch", "expired", "missingRoot", "intermediateOnly",
                                               "missingIntermediate"}) {
                client.present(fixture);
                try {
                    client.discover();
                    throw new AssertionError("Offered trust for " + fixture);
                } catch (java.security.cert.CertificateException | SSLException rejected) {
                    if ((fixture.equals("mismatch") || fixture.equals("second"))
                            && !(rejected instanceof javax.net.ssl.SSLPeerUnverifiedException)) {
                        throw new AssertionError("Expected wrong address or fingerprint", rejected);
                    }
                    if (client.hasCandidate()) throw new AssertionError("Retained a candidate for " + fixture);
                    trace.append(fixture).append(" no offer: ").append(rejected.getClass().getSimpleName()).append('\n');
                }
            }
            client.present("fullChain");
            if (client.discover() != null || !client.hasCandidate()) throw new AssertionError("Expected complete chain");
            client.present("second");
            try {
                client.confirm();
                throw new AssertionError("Unexpected root between discovery and confirmation");
            } catch (javax.net.ssl.SSLHandshakeException expected) {
                if (client.hasCandidate()) throw new AssertionError("Stale confirmation after failed retry");
            }
            client.present("first");
            if (client.discover() != null) throw new AssertionError("Failed confirmation persisted");
            client.confirm();
            client.rotate();
            if (client.discover() != null) throw new AssertionError("Unexpected rotation");
            client.present("first");
            try {
                client.confirm();
                throw new AssertionError("Rotation applied to a different root");
            } catch (javax.net.ssl.SSLHandshakeException expected) {
                if (client.hasCandidate()) throw new AssertionError("Stale rotation");
            }
            if (!"Offline Lab".equals(client.discover())) throw new AssertionError("Lost previous trust");
            trace.append("PASS ").append(client.exchanges)
                    .append(" private exchanges including interrupted confirmations\n");
        }
    }

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try (LocalServer local = new LocalServer(getTargetContext().getAssets())) {
            server = local;
            trace.append("Android ").append(android.os.Build.VERSION.RELEASE)
                    .append(" API ").append(android.os.Build.VERSION.SDK_INT).append('\n');
            runCases();
            verifyFirstContact();
            output.putString("result", "PASS " + cases + " loopback exchanges");
            output.putString("trace", trace.toString());
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("trace", trace.toString());
            output.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, output);
        }
    }
}

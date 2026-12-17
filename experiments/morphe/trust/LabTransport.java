package lab.pwm.trust;

import android.content.res.AssetManager;
import java.io.InputStream;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import java.util.Objects;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.TrustManager;
import org.json.JSONObject;

/** One disposable, loopback-only origin. No input from the device or user. */
public final class LabTransport implements AutoCloseable {
    private final AssetManager assets;
    private final LocalServer server;
    private X509Certificate accepted;
    private X509Certificate candidate;
    private String fixture = "first";
    private String reference = "a.pem";
    int exchanges;

    public LabTransport(AssetManager assets) throws Exception {
        this.assets = assets;
        server = new LocalServer(assets);
    }

    public String address() {
        return server.origin.substring("https://".length());
    }

    public void rotate() {
        fixture = "second";
        reference = "b.pem";
    }

    void present(String next) {
        fixture = next;
    }

    public void cancel() {
        candidate = null;
    }

    public boolean hasCandidate() {
        return candidate != null;
    }

    /** Simulate a pretrusted C only in the exercise, without changing Android trust. */
    public String switchToFixtureC() throws Exception {
        fixture = "systemTest";
        try (InputStream input = assets.open("c.pem")) {
            X509Certificate c = (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(input);
            String name = exchange("/server", 200, new TrustTest.Observer(c)).getString("server_name");
            if (!"Offline Lab".equals(name)) throw new AssertionError("Wrong service");
            accepted = null;
            candidate = null;
            return name;
        }
    }

    /** Fetch a name or verify the presented root against an independent test fixture. */
    public String discover() throws Exception {
        candidate = null;
        TrustTest.Observer observer = new TrustTest.Observer(accepted);
        try {
            return exchange("/server", 200, observer).getString("server_name");
        } catch (SSLHandshakeException failure) {
            X509Certificate[] chain = observer.chain;
            if (chain == null || chain.length < 2) throw failure;
            X509Certificate root = chain[chain.length - 1];
            root.checkValidity();
            chain[0].checkValidity();
            root.verify(root.getPublicKey());
            if (root.getBasicConstraints() < 0 || !root.getSubjectX500Principal().equals(root.getIssuerX500Principal())) {
                throw failure;
            }
            try (InputStream input = assets.open(reference)) {
                if (!root.equals(CertificateFactory.getInstance("X.509").generateCertificate(input))) {
                    throw new SSLPeerUnverifiedException("Unexpected lab root fingerprint");
                }
            }
            new TrustTest.Observer(root).checkServerTrusted(chain, observer.authType);
            var names = chain[0].getSubjectAlternativeNames();
            if (names == null || names.stream().noneMatch(entry ->
                    Integer.valueOf(7).equals(entry.get(0)) && "127.0.0.1".equals(entry.get(1)))) {
                throw new SSLPeerUnverifiedException("Expected this fixture's loopback IP");
            }
            candidate = root;
            return null;
        }
    }

    public String fingerprint() throws Exception {
        byte[] bytes = MessageDigest.getInstance("SHA-256").digest(candidate.getEncoded());
        return HexFormat.of().withUpperCase().formatHex(bytes);
    }

    public String confirm() throws Exception {
        X509Certificate root = Objects.requireNonNull(candidate);
        candidate = null;
        String name = exchange("/server", 200, new TrustTest.Observer(root)).getString("server_name");
        if (!"Offline Lab".equals(name)) throw new AssertionError("Wrong service");
        accepted = root;
        return name;
    }

    /** Empty requests yield fixed example states, never credentials, codes or tokens. */
    public String submit(String path, boolean reject) throws Exception {
        if (accepted == null || candidate != null) throw new AssertionError("Unconfirmed origin");
        if (!path.equals("/session") && !path.equals("/session/totp")) throw new AssertionError(path);
        return exchange(path, reject ? 401 : 200, new TrustTest.Observer(accepted)).getString("example");
    }

    private JSONObject exchange(String path, int status, TrustTest.Observer observer) throws Exception {
        exchanges++;
        FutureTask<String> serving = new FutureTask<>(() -> server.serve(fixture, status));
        new Thread(serving).start();
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{observer}, null);
        HttpsURLConnection http = (HttpsURLConnection) new URL(server.origin + path).openConnection(Proxy.NO_PROXY);
        http.setSSLSocketFactory(context.getSocketFactory());
        http.setConnectTimeout(5000);
        http.setReadTimeout(5000);
        http.setInstanceFollowRedirects(false);
        if (!path.equals("/server")) {
            http.setRequestMethod("POST");
            http.setFixedLengthStreamingMode(0);
            http.setDoOutput(true);
        }
        String expected = null;
        try {
            if (http.getDoOutput()) http.getOutputStream().close();
            int actual = http.getResponseCode();
            expected = path;
            if (actual != status) throw new AssertionError("Unexpected status " + actual);
            try (InputStream response = actual == 200 ? http.getInputStream() : http.getErrorStream()) {
                return new JSONObject(new String(response.readAllBytes(), StandardCharsets.UTF_8));
            }
        } finally {
            http.disconnect();
            if (!Objects.equals(expected, serving.get(8, TimeUnit.SECONDS))) throw new AssertionError("Wrong request");
        }
    }

    @Override public void close() throws java.io.IOException {
        server.close();
    }
}

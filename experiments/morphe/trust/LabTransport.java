package lab.pwm.trust;

import android.content.res.AssetManager;
import android.util.AtomicFile;
import java.io.File;
import java.io.IOException;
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
    private final AtomicFile history;
    private X509Certificate accepted;
    private X509Certificate candidate;
    private String fixture = "first";
    private String reference = "a.pem";
    private boolean seen;
    int exchanges;

    public LabTransport(AssetManager assets) throws Exception {
        this(assets, null, 0);
    }

    /** Restore only this fixed loopback origin, using the two independent public lab anchors. */
    public LabTransport(AssetManager assets, File folder, int port) throws Exception {
        this.assets = assets;
        history = folder == null ? null : new AtomicFile(new File(folder, "trust-127.0.0.1-" + port));
        if (history != null && history.getBaseFile().exists()) {
            String record = new String(history.readFully(), StandardCharsets.US_ASCII);
            if (!record.equals("seen")) accepted = restore(record);
            seen = true;
        }
        server = new LocalServer(assets, port);
    }

    private X509Certificate restore(String record) throws Exception {
        for (String file : new String[]{"a.pem", "b.pem"}) {
            try (InputStream input = assets.open(file)) {
                X509Certificate root = (X509Certificate) CertificateFactory.getInstance("X.509")
                        .generateCertificate(input);
                if (record.equals(fingerprint(root))) return root;
            }
        }
        throw new IOException("Unknown lab binding");
    }

    /** Commit only after validated discovery. A policy success keeps just the visit marker. */
    private void remember(X509Certificate root) throws Exception {
        if (history != null && (!seen || !Objects.equals(accepted, root))) {
            byte[] record = (root == null ? "seen" : fingerprint(root)).getBytes(StandardCharsets.US_ASCII);
            var output = history.startWrite();
            try {
                output.write(record);
                history.finishWrite(output);
            } catch (IOException failure) {
                history.failWrite(output);
                throw failure;
            }
            if (!MessageDigest.isEqual(history.readFully(), record)) throw new IOException("Binding not saved");
        }
        accepted = root;
        seen = true;
    }

    public String address() {
        return server.origin.substring("https://".length());
    }

    public void rotate() {
        fixture = "second";
        reference = "b.pem";
    }

    public void present(String next) {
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
        return discover(200);
    }

    private String discover(int status) throws Exception {
        candidate = null;
        TrustTest.Observer observer = new TrustTest.Observer(accepted);
        try {
            return exchange("/server", status, observer).getString("server_name");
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

    /** Prefer Android policy and drop this origin's private binding only after valid discovery. */
    public String discoverWithPolicy(int fixtureStatus) throws Exception {
        cancel();
        try {
            JSONObject reply = exchange("/server", fixtureStatus, null);
            if (!"Offline Lab".equals(reply.opt("server_name"))) {
                throw new IOException("Invalid discovery response");
            }
            remember(null);
            return reply.getString("server_name");
        } catch (SSLHandshakeException failure) {
            Throwable cause = failure;
            while (cause != null && !(cause instanceof java.security.cert.CertPathValidatorException)) {
                cause = cause.getCause();
            }
            if (cause == null) throw failure;
            return discover(fixtureStatus);
        }
    }

    public int exchangeCount() {
        return exchanges;
    }

    public boolean seen() {
        return seen;
    }

    public String acceptedFingerprint() throws Exception {
        return accepted == null ? null : fingerprint(accepted);
    }

    public String fingerprint() throws Exception {
        return fingerprint(candidate);
    }

    private static String fingerprint(X509Certificate certificate) throws Exception {
        byte[] bytes = MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
        return HexFormat.of().withUpperCase().formatHex(bytes);
    }

    public String confirm() throws Exception {
        X509Certificate root = Objects.requireNonNull(candidate);
        candidate = null;
        String name = exchange("/server", 200, new TrustTest.Observer(root)).getString("server_name");
        if (!"Offline Lab".equals(name)) throw new AssertionError("Wrong service");
        remember(root);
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
        HttpsURLConnection http = (HttpsURLConnection) new URL(server.origin + path).openConnection(Proxy.NO_PROXY);
        if (observer != null) {
            SSLContext context = SSLContext.getInstance("TLS");
            context.init(null, new TrustManager[]{observer}, null);
            http.setSSLSocketFactory(context.getSocketFactory());
        }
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
            if (path.equals("/server") && actual != 200) throw new IOException("HTTP " + actual);
            try (InputStream response = actual == 200 ? http.getInputStream() : http.getErrorStream()) {
                return new JSONObject(new String(response.readAllBytes(), StandardCharsets.UTF_8));
            }
        } finally {
            http.disconnect();
            if (!Objects.equals(expected, serving.get(8, TimeUnit.SECONDS))) throw new AssertionError("Wrong request");
        }
    }

    @Override public void close() throws IOException {
        server.close();
    }
}

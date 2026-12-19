package lab.pwm.trust;

import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.net.URL;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** Prepare one endpoint's TLS trust without sending an HTTP request. */
public final class FormTrust {
    public record Proposal(X509Certificate root, SSLSocketFactory factory, boolean needsApproval) {}

    private FormTrust() {}

    public static Proposal inspect(URL endpoint, X509Certificate known) throws Exception {
        PeerTrust observer = new PeerTrust(known);
        SSLSocketFactory factory = observer.factory();
        try {
            verify(endpoint, factory);
            if (known != null) known.checkValidity();
            return new Proposal(known, factory, false);
        } catch (SSLHandshakeException failure) {
            X509Certificate candidate = observer.candidate(failure);
            if (candidate.equals(known)) throw failure;
            SSLSocketFactory proposed = new PeerTrust(candidate).factory();
            verify(endpoint, proposed);
            return new Proposal(candidate, proposed, true);
        }
    }

    private static void verify(URL endpoint, SSLSocketFactory factory) throws Exception {
        if (!"https".equals(endpoint.getProtocol()) || endpoint.getHost().isEmpty()
                || endpoint.getUserInfo() != null) throw new SSLPeerUnverifiedException("HTTPS origin required");
        int port = endpoint.getPort() < 0 ? 443 : endpoint.getPort();
        try (Socket transport = new Socket(Proxy.NO_PROXY)) {
            transport.connect(new InetSocketAddress(endpoint.getHost(), port), 3000);
            try (SSLSocket socket = (SSLSocket) factory.createSocket(transport, endpoint.getHost(), port, true)) {
                socket.setSoTimeout(3500);
                socket.startHandshake();
                if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(endpoint.getHost(), socket.getSession())) {
                    throw new SSLPeerUnverifiedException("Server name mismatch");
                }
            }
        }
    }

    public static String fingerprint(X509Certificate certificate) throws Exception {
        return HexFormat.of().withUpperCase().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(certificate.getEncoded()));
    }
}

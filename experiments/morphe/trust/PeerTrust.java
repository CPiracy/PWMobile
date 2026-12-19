package lab.pwm.trust;

import java.io.InputStream;
import java.security.KeyStore;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

/** Observe the peer chain while leaving every verification decision to Android. */
public final class PeerTrust implements X509TrustManager {
    private final X509TrustManager delegate;
    X509Certificate[] chain;
    private String authType;

    public PeerTrust(X509Certificate anchor) throws Exception {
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

    /** Create a TLS factory for one exercise connection, preserving hostname verification. */
    public SSLSocketFactory factory() throws Exception {
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{this}, null);
        return context.getSocketFactory();
    }

    /** Verify the rejected loopback chain against the separately issued public lesson certificate. */
    public X509Certificate verifiedRoot(SSLHandshakeException failure, InputStream reference) throws Exception {
        X509Certificate root = loopbackCandidate(failure);
        if (!root.equals(CertificateFactory.getInstance("X.509").generateCertificate(reference))) {
            throw new SSLPeerUnverifiedException("Unexpected lab root fingerprint");
        }
        return root;
    }

    /** Validate a proposed loopback root without granting trust or sending HTTP data. */
    X509Certificate loopbackCandidate(SSLHandshakeException failure) throws Exception {
        X509Certificate root = candidate(failure);
        var names = chain[0].getSubjectAlternativeNames();
        if (names == null || names.stream().noneMatch(entry ->
                Integer.valueOf(7).equals(entry.get(0)) && "127.0.0.1".equals(entry.get(1)))) {
            throw new SSLPeerUnverifiedException("Expected this fixture's loopback IP");
        }
        return root;
    }

    /** Validate the private chain. The caller must separately verify the requested hostname. */
    X509Certificate candidate(SSLHandshakeException failure) throws Exception {
        if (chain == null || chain.length < 2) throw failure;
        X509Certificate root = chain[chain.length - 1];
        root.checkValidity();
        chain[0].checkValidity();
        root.verify(root.getPublicKey());
        if (root.getBasicConstraints() < 0 || !root.getSubjectX500Principal().equals(root.getIssuerX500Principal())) {
            throw failure;
        }
        new PeerTrust(root).checkServerTrusted(chain, authType);
        return root;
    }
}

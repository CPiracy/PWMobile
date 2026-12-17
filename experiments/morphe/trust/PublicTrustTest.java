package lab.pwm.trust;

import android.app.Instrumentation;
import android.os.Bundle;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.List;
import javax.net.ssl.SNIHostName;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** Optional handshake with example.org using only platform trust and a dedicated test port. */
public final class PublicTrustTest extends Instrumentation {
    private static final String HOST = "example.org";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        try (Socket channel = new Socket()) {
            channel.connect(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 18443), 5000);
            channel.setSoTimeout(8000);
            SSLSocketFactory factory = (SSLSocketFactory) SSLSocketFactory.getDefault();
            try (SSLSocket tls = (SSLSocket) factory.createSocket(channel, HOST, 443, true)) {
                SSLParameters parameters = tls.getSSLParameters();
                parameters.setEndpointIdentificationAlgorithm("HTTPS");
                parameters.setServerNames(List.of(new SNIHostName(HOST)));
                tls.setSSLParameters(parameters);
                tls.startHandshake();
                output.putString("result", "PASS " + HOST + " " + tls.getSession().getProtocol()
                        + " " + tls.getSession().getPeerPrincipal().getName());
            }
            finish(-1, output);
        } catch (Throwable failure) {
            output.putString("failure", android.util.Log.getStackTraceString(failure));
            finish(1, output);
        }
    }
}

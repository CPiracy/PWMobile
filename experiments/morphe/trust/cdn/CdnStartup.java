package lab.pwm.trust;

import java.io.IOException;
import java.net.URL;
import java.util.Objects;
import javax.net.ssl.SSLSocketFactory;

/** Owns one startup attempt. Close on cancellation, logout, server change or failure. */
final class CdnStartup implements AutoCloseable {
    private URL origin;
    private SSLSocketFactory tls;
    private boolean formsFinished;
    private boolean closed;
    private CdnRelay relay;

    /** Supply the trusted resource base only after sign-in has succeeded. */
    synchronized void authenticated(URL endpoint, SSLSocketFactory factory) throws IOException {
        if (closed || relay != null) return;
        origin = Objects.requireNonNull(endpoint);
        tls = Objects.requireNonNull(factory);
        startIfReady();
    }

    synchronized void formsFinished() throws IOException {
        if (closed) return;
        formsFinished = true;
        startIfReady();
    }

    private void startIfReady() throws IOException {
        if (formsFinished && origin != null && relay == null) {
            relay = new CdnRelay(origin, tls);
        }
    }

    synchronized boolean updateEnabled() {
        return relay != null;
    }

    /** Return no route, including for the world list, until the listener is ready. */
    synchronized String baseUrl() {
        return relay == null ? null : relay.baseUrl();
    }

    @Override public synchronized void close() {
        closed = true;
        if (relay != null) relay.close();
        relay = null;
        origin = null;
        tls = null;
    }
}

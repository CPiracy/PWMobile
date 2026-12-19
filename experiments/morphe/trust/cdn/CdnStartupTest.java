package lab.pwm.trust;

import java.io.IOException;
import java.net.URL;
import javax.net.ssl.SSLSocketFactory;

/** Exercise both callback orders with the real relay and a disposable CDN. */
final class CdnStartupTest {
    static void run(URL origin, SSLSocketFactory tls) throws Exception {
        try (CdnStartup cancelled = new CdnStartup()) {
            cancelled.formsFinished();
            blocked(cancelled);
            cancelled.close();
            cancelled.authenticated(origin, tls);
            blocked(cancelled);
        }
        try (CdnStartup early = new CdnStartup()) {
            early.authenticated(origin, tls);
            blocked(early);
            early.formsFinished();
            ready(early);
        }
        try (CdnStartup late = new CdnStartup()) {
            late.formsFinished();
            blocked(late);
            late.authenticated(origin, tls);
            ready(late);
        }
    }

    static void blocked(CdnStartup startup) throws IOException {
        if (startup.updateEnabled() || startup.baseUrl() != null) {
            throw new IOException("CDN exposed before completion");
        }
    }

    static void ready(CdnStartup startup) throws Exception {
        String base = startup.baseUrl();
        if (!startup.updateEnabled() || base == null) throw new IOException("CDN unavailable");
        startup.formsFinished();
        if (!base.equals(startup.baseUrl())) throw new IOException("Relay restarted");
        CdnRelayTest.expect(base + "/1799/conf/serverlist/Android_ZS.txt", "GET", null, 200, "cdn-ok\n", null);
    }
}

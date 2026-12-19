package lab.pwm.trust;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.SSLSocketFactory;

/** Check the relay against a server containing check.txt with the bytes "cdn-ok\n". */
final class CdnRelayTest {
    static void run(URL origin, SSLSocketFactory tls) throws Exception {
        try (CdnRelay relay = new CdnRelay(origin, tls)) {
            String base = relay.baseUrl();
            URL local = new URL(base);
            if (!"127.0.0.1".equals(local.getHost()) || local.getPort() <= 0
                    || !base.equals("http://127.0.0.1:" + local.getPort())) {
                throw new IOException("Expected a loopback URL with only a port");
            }
            expect(base + "/check.txt?rev=1", "GET", null, 200, "cdn-ok\n", null);
            expect(base + "/check.txt", "HEAD", null, 200, "", null);
            expect(base + "/check.txt", "GET", "bytes=1-3", 206, "dn-", "bytes 1-3/7");
            expect(base + "/check.txt", "GET", "bytes=99-", 416, "", "bytes */7");
            expect(base + "/missing", "GET", null, 404, null, null);
            expect(base + "/check.txt", "POST", null, 405, null, null);
            expect(base + "/%2e%2e%2fcheck.txt", "GET", null, 400, null, null);
        }
    }

    private static void expect(String address, String method, String range, int code,
                               String body, String interval) throws Exception {
        var request = (HttpURLConnection) new URL(address).openConnection(Proxy.NO_PROXY);
        request.setRequestMethod(method);
        request.setConnectTimeout(2000);
        request.setReadTimeout(5000);
        request.setInstanceFollowRedirects(false);
        if (range != null) request.setRequestProperty("Range", range);
        try {
            int actual = request.getResponseCode();
            if (actual != code) throw new IOException("Expected " + code + ", got " + actual);
            if (interval != null && !interval.equals(request.getHeaderField("Content-Range"))) {
                throw new IOException("Wrong Content-Range");
            }
            if (code == 200 && request.getContentLength() != 7) throw new IOException("Wrong length");
            if (body != null && code < 400) {
                try (var stream = request.getInputStream()) {
                    if (!body.equals(new String(stream.readNBytes(8), StandardCharsets.UTF_8))) {
                        throw new IOException("Wrong bytes");
                    }
                }
            }
        } finally {
            request.disconnect();
        }
    }
}

package lab.pwm.trust;

import android.content.res.AssetManager;
import java.io.BufferedReader;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;

/** Serve exactly one synthetic HTTPS exchange per case, always on loopback. */
final class LocalServer implements AutoCloseable {
    private final AssetManager assets;
    private final ServerSocket listener;
    final String origin;

    LocalServer(AssetManager assets) throws IOException {
        this(assets, 0);
    }

    LocalServer(AssetManager assets, int port) throws IOException {
        this.assets = assets;
        listener = new ServerSocket();
        listener.setReuseAddress(true);
        listener.bind(new InetSocketAddress("127.0.0.1", port), 1);
        listener.setSoTimeout(7000);
        origin = "https://127.0.0.1:" + listener.getLocalPort();
    }

    private SSLContext context(String fixture) throws Exception {
        KeyStore keys = KeyStore.getInstance("PKCS12");
        try (InputStream stream = assets.open(fixture + ".p12")) {
            keys.load(stream, "localtest".toCharArray());
        }
        KeyManagerFactory managers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        managers.init(keys, "localtest".toCharArray());
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(managers.getKeyManagers(), null, null);
        return context;
    }

    /** Return the actual request path, or null if TLS failed before HTTP. */
    String serve(String fixture, int status) throws Exception {
        SSLContext context = context(fixture.equals("missingName") ? "systemTest" : fixture);
        try (Socket client = listener.accept();
             SSLSocket tls = (SSLSocket) context.getSocketFactory().createSocket(
                     client, "127.0.0.1", client.getPort(), true)) {
            tls.setUseClientMode(false);
            tls.setSoTimeout(5000);
            BufferedReader reader = new BufferedReader(new InputStreamReader(
                    tls.getInputStream(), StandardCharsets.US_ASCII));
            String request;
            try {
                tls.startHandshake();
                request = reader.readLine();
            } catch (SSLException | EOFException expected) {
                return null;
            }
            if (request == null) return null;
            String path = request.split(" ")[1];
            boolean form = path.equals("/session") || path.equals("/session/totp");
            boolean discovery = path.equals("/server") || path.equals("/server/ca");
            if (!(form && request.startsWith("POST ")) && !(discovery && request.startsWith("GET "))) {
                throw new AssertionError("Unexpected request");
            }
            String header;
            while (!(header = reader.readLine()).isEmpty()) {
                String name = header.split(":", 2)[0];
                if (name.equalsIgnoreCase("Authorization") || name.equalsIgnoreCase("Cookie")
                        || name.equalsIgnoreCase("Transfer-Encoding")
                        || (name.equalsIgnoreCase("Content-Length") && !header.endsWith(": 0"))) {
                    throw new AssertionError("Fixture expects no credentials or body");
                }
            }
            String type = "application/json";
            byte[] body = "{\"server_name\":\"Offline Lab\"}".getBytes(StandardCharsets.UTF_8);
            if (form) {
                String state = path.equals("/session")
                        ? (status == 200 ? "code" : "bad_login") : (status == 200 ? "done" : "bad_code");
                body = ("{\"example\":\"" + state + "\"}").getBytes(StandardCharsets.UTF_8);
            }
            if (fixture.equals("missingName")) body = "{}".getBytes(StandardCharsets.UTF_8);
            if (path.equals("/server/ca")) {
                type = "application/x-pem-file";
                try (InputStream stream = assets.open("a.pem")) {
                    body = stream.readAllBytes();
                }
            }
            String headers = "HTTP/1.1 " + status + " Lab\r\nConnection: close\r\n"
                    + (status == 302 ? "Location: /server/ca\r\n" : "")
                    + "Content-Type: " + type + "\r\nContent-Length: " + body.length + "\r\n\r\n";
            tls.getOutputStream().write(headers.getBytes(StandardCharsets.US_ASCII));
            tls.getOutputStream().write(body);
            tls.getOutputStream().flush();
            return path;
        }
    }

    @Override public void close() throws IOException {
        listener.close();
    }
}

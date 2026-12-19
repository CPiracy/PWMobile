package lab.pwm.trust;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.Proxy;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSocketFactory;

/** Stream read-only resources from one trusted HTTPS base to a loopback URL. */
final class CdnRelay implements AutoCloseable {
    private final ServerSocket listener;
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(
            0, 4, 30, TimeUnit.SECONDS, new SynchronousQueue<>());
    private final Set<Socket> clients = ConcurrentHashMap.newKeySet();
    private final String base;
    private final String prefix;
    private final SSLSocketFactory tls;

    CdnRelay(URL origin, SSLSocketFactory tls) throws IOException {
        if (!"https".equals(origin.getProtocol()) || origin.getHost().isEmpty()
                || origin.getUserInfo() != null || origin.getQuery() != null || origin.getRef() != null) {
            throw new IllegalArgumentException("Expected an HTTPS resource base");
        }
        this.tls = tls;
        base = origin.toExternalForm().replaceFirst("/+$", "");
        byte[] secret = new byte[24];
        new SecureRandom().nextBytes(secret);
        prefix = "/" + Base64.getUrlEncoder().withoutPadding().encodeToString(secret);
        listener = new ServerSocket(0, 4, InetAddress.getByName("127.0.0.1"));
        new Thread(this::accept, "cdn-loopback").start();
    }

    /** Return the per-instance capability URL. Never log or persist it. */
    String baseUrl() {
        return "http://127.0.0.1:" + listener.getLocalPort() + prefix;
    }

    private void accept() {
        try {
            while (!listener.isClosed()) {
                Socket client = listener.accept();
                clients.add(client);
                try {
                    workers.execute(() -> serve(client));
                } catch (java.util.concurrent.RejectedExecutionException busy) {
                    clients.remove(client);
                    client.close();
                }
            }
        } catch (IOException stopped) {
            close();
        }
    }

    private void serve(Socket client) {
        try (client) {
            client.setSoTimeout(3000);
            String[] lines = headers(new BufferedInputStream(client.getInputStream()));
            String[] request = lines[0].split(" ");
            OutputStream out = client.getOutputStream();
            if (request.length != 3 || !request[2].matches("HTTP/1\\.[01]")) {
                error(out, 400);
            } else if (!request[1].startsWith(prefix + "/")) {
                error(out, 404);
            } else if (!"GET".equals(request[0]) && !"HEAD".equals(request[0])) {
                error(out, 405);
            } else {
                forward(request[0], request[1].substring(prefix.length()), lines, out);
            }
        } catch (IOException disconnected) {
            return;
        } finally {
            clients.remove(client);
        }
    }

    private static String[] headers(BufferedInputStream input) throws IOException {
        byte[] data = new byte[8192];
        for (int i = 0; i < data.length; i++) {
            int b = input.read();
            if (b < 0 || b > 126 || (b < 32 && b != 10 && b != 13)) break;
            data[i] = (byte)b;
            if (i >= 3 && b == 10 && data[i-1] == 13 && data[i-2] == 10 && data[i-3] == 13) {
                return new String(data, 0, i-3, StandardCharsets.US_ASCII).split("\r\n");
            }
        }
        throw new IOException("Incomplete or oversized HTTP header");
    }

    private void forward(String method, String target, String[] lines, OutputStream out) throws IOException {
        URI uri;
        try {
            uri = URI.create(target);
        } catch (IllegalArgumentException invalid) {
            error(out, 400);
            return;
        }
        String path = uri.getPath();
        if (target.startsWith("//") || uri.getRawFragment() != null || path.contains("\\")
                || path.contains("%") || path.contains("\0") || path.contains("\r") || path.contains("\n")
                || path.contains("//")) {
            error(out, 400);
            return;
        }
        for (String part : path.split("/")) {
            if (part.equals("..") || part.equals(".")) {
                error(out, 400);
                return;
            }
        }
        var remote = (HttpsURLConnection) new URL(base + target).openConnection(Proxy.NO_PROXY);
        boolean started = false;
        try {
            remote.setSSLSocketFactory(tls);
            remote.setInstanceFollowRedirects(false);
            remote.setUseCaches(false);
            remote.setConnectTimeout(3000);
            remote.setReadTimeout(15000);
            remote.setRequestMethod(method);
            remote.setRequestProperty("Accept-Encoding", "identity");
            for (String line : lines) {
                int colon = line.indexOf(':');
                if (colon < 1) continue;
                String name = line.substring(0, colon);
                if (name.equalsIgnoreCase("Range") || name.equalsIgnoreCase("If-Range")) {
                    remote.setRequestProperty(name, line.substring(colon + 1).trim());
                }
            }
            int code = remote.getResponseCode();
            if (code < 200 || code >= 300 && code < 400) {
                error(out, 502);
                return;
            }
            StringBuilder response = new StringBuilder("HTTP/1.1 " + code + " CDN\r\nConnection: close\r\n");
            for (String name : new String[]{"Content-Type", "Content-Length", "Content-Range",
                    "Accept-Ranges", "ETag", "Last-Modified", "Content-Encoding"}) {
                String value = remote.getHeaderField(name);
                if (value != null && !value.contains("\r") && !value.contains("\n")) {
                    response.append(name).append(": ").append(value).append("\r\n");
                }
            }
            started = true;
            out.write(response.append("\r\n").toString().getBytes(StandardCharsets.ISO_8859_1));
            if ("HEAD".equals(method)) return;
            try (var body = code >= 400 ? remote.getErrorStream() : remote.getInputStream()) {
                if (body == null) return;
                byte[] buffer = new byte[65536];
                int count;
                while ((count = body.read(buffer)) != -1) out.write(buffer, 0, count);
            }
        } catch (IOException failed) {
            if (!started) error(out, 502);
        } finally {
            remote.disconnect();
        }
    }

    private static void error(OutputStream out, int code) throws IOException {
        out.write(("HTTP/1.1 " + code + " Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                .getBytes(StandardCharsets.US_ASCII));
    }

    @Override public void close() {
        try {
            listener.close();
        } catch (IOException ignored) {}
        workers.shutdownNow();
        for (Socket client : clients) {
            try {
                client.close();
            } catch (IOException ignored) {}
        }
    }
}

package lab.pwm.auth;

import java.net.URI;

/** Keeps the resource endpoint only for the current process and server. */
final class CdnSelection {
    private String server;
    private String url;

    synchronized void update(String source, String value) {
        clear();
        if (source == null || source.isBlank() || value == null) return;
        URI uri;
        try {
            uri = URI.create(value);
        } catch (IllegalArgumentException malformed) {
            return;
        }
        if (!"https".equalsIgnoreCase(uri.getScheme()) && !"http".equalsIgnoreCase(uri.getScheme())) return;
        if (uri.getHost() == null || uri.getRawUserInfo() != null
                || uri.getPort() == 0 || uri.getPort() > 65535) return;
        server = source;
        url = value;
    }

    synchronized String urlFor(String currentServer) {
        if (server != null && !server.equals(currentServer)) clear();
        return url;
    }

    synchronized void clear() {
        server = null;
        url = null;
    }
}

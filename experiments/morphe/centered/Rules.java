package lab.pwm.dialog;

/** Shared input validation for the local lessons. */
final class Rules {
    static String origin(String input) {
        String address = input.strip().toLowerCase(java.util.Locale.ROOT);
        try {
            var uri = java.net.URI.create(address.contains("://") ? address : "https://" + address);
            int port = uri.getPort();
            if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getRawUserInfo() != null
                    || uri.getRawAuthority().endsWith(":") || uri.getRawAuthority().contains("%")
                    || port == 0 || port > 65535 || uri.getRawQuery() != null || uri.getRawFragment() != null
                    || !("".equals(uri.getRawPath()) || "/".equals(uri.getRawPath()))) return null;
            return "https://" + uri.getHost() + ":" + (port == -1 ? 443 : port);
        } catch (IllegalArgumentException malformed) {
            return null;
        }
    }

    static boolean present(CharSequence text) {
        return text.codePoints().anyMatch(c -> !Character.isWhitespace(c) && !Character.isSpaceChar(c));
    }

    static boolean login(CharSequence user, CharSequence password) {
        return present(user) && password.length() != 0;
    }

    static boolean code(CharSequence value) {
        return value.length() == 6 && value.chars().allMatch(c -> c >= '0' && c <= '9');
    }
}

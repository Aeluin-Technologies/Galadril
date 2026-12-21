package galadril.acquisition;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * One immutable, read-only operator mount. The pod network policy must pin the corresponding
 * destinations even after DNS changes. Numeric loopback is reserved for isolated sidecars.
 */
public record Endpoint(String driver, String host, int port, String path, int timeoutMillis,
        String username, String credential) {
    private static final Pattern NAME = Pattern.compile("[a-z][a-z0-9_-]{0,62}");
    private static final Pattern LABEL = Pattern.compile("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?");
    private static final Pattern PART = Pattern.compile("[a-zA-Z0-9._~-]+");
    private static final Set<String> RESERVED = Set.of("local", "internal", "localhost", "svc",
            "localdomain", "home", "lan", "onion", "arpa");

    /** Reject ambiguous authorities, interpolation, redirects encoded into paths and file URLs. */
    public Endpoint {
        if (!NAME.matcher(driver).matches() || !validHost(host) || port < 1 || port > 65535
                || timeoutMillis < 100 || timeoutMillis > 5000 || !validPath(path)
                || !plain(username, 128) || !plain(credential, 4096)) {
            throw new IllegalArgumentException("invalid acquisition profile");
        }
    }

    private static boolean plain(String value, int limit) {
        return value.length() <= limit && value.chars().allMatch(c -> c >= 33 && c <= 126);
    }

    private static boolean validPath(String path) {
        if (path.equals("/")) return true;
        if (path.length() > 1024 || !path.startsWith("/")) return false;
        for (String part : path.substring(1).split("/", -1)) {
            if (!PART.matcher(part).matches() || part.equals(".") || part.equals("..")) return false;
        }
        return true;
    }

    private static boolean validHost(String host) {
        if (host.length() > 253) return false;
        if (host.equals("127.0.0.1")) return true;
        String[] parts = host.split("\\.", -1);
        if (parts.length < 2) return false;
        String suffix = parts[parts.length - 1];
        if (suffix.matches("[a-z]{2,63}")) {
            for (String part : parts) {
                if (!LABEL.matcher(part).matches() || part.startsWith("xn--")) return false;
            }
            return !RESERVED.contains(suffix);
        }
        if (parts.length != 4) return false;
        for (String part : parts) {
            if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) return false;
        }
        int second = Integer.parseInt(parts[1]);
        return parts[0].equals("10") || (parts[0].equals("192") && second == 168)
                || (parts[0].equals("172") && second >= 16 && second <= 31);
    }

    /** Parse one canonical Gateway origin under the same host restrictions as the data plane. */
    static URI gatewayOrigin(String value) throws Rejected {
        try {
            var uri = new URI(value);
            String host = uri.getHost();
            if (host == null || !validHost(host) || uri.getPort() < 1 || uri.getPort() > 65535
                    || !value.equals(uri.getScheme() + "://" + host + ":" + uri.getPort())
                    || !("https".equals(uri.getScheme())
                    || ("http".equals(uri.getScheme()) && "127.0.0.1".equals(host)))) {
                throw new Rejected();
            }
            return uri;
        } catch (URISyntaxException malformed) {
            throw new Rejected();
        }
    }

    @Override
    public String toString() {
        return "Endpoint[redacted]";
    }
}

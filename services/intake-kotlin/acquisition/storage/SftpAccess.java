package galadril.acquisition;

import java.util.Arrays;
import java.util.Base64;

/** One pinned OpenSSH Ed25519 public key and one password from a single operator mount. */
record SftpAccess(String key, String password) {
    private static final byte[] PREFIX = Base64.getDecoder().decode("AAAAC3NzaC1lZDI1NTE5AAAAIA==");

    /** Reject malformed key blobs and ambiguous entries before contacting any host. */
    static SftpAccess parse(String value) {
        if (value.indexOf(':') != 68 || value.length() < 70) return null;
        String key = value.substring(0, 68);
        try {
            byte[] raw = Base64.getDecoder().decode(key);
            if (raw.length != PREFIX.length + 32
                    || !Arrays.equals(raw, 0, PREFIX.length, PREFIX, 0, PREFIX.length)) return null;
            return new SftpAccess(key, value.substring(69));
        } catch (IllegalArgumentException invalid) {
            return null;
        }
    }

    @Override public String toString() {
        return "SftpAccess[redacted]";
    }
}

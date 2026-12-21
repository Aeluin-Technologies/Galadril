package galadril.acquisition;

import java.util.Base64;
import java.util.List;

/** Reject malformed trust anchors before connecting, including injected known-host entries. */
public final class SftpAccessTest {
    public static void main(String[] args) {
        byte[] key = new byte[51];
        byte[] prefix = Base64.getDecoder().decode("AAAAC3NzaC1lZDI1NTE5AAAAIA==");
        System.arraycopy(prefix, 0, key, 0, prefix.length);
        String encoded = Base64.getEncoder().encodeToString(key);
        for (String invalid : List.of("", encoded, encoded + ":", ":canary", "key:canary",
                encoded + "\n:canary", encoded + "x:canary", "A".repeat(68) + ":canary")) {
            if (SftpAccess.parse(invalid) != null) throw new AssertionError("invalid host key accepted");
        }
        var access = SftpAccess.parse(encoded + ":canary:one");
        if (access == null || !access.key().equals(encoded) || !access.password().equals("canary:one")
                || access.toString().contains("canary") || access.toString().contains(encoded)) {
            throw new AssertionError("credential framing or redaction failed");
        }
    }
}

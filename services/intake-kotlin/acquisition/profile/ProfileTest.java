package galadril.acquisition;

import java.util.List;

/** Operator profiles must never parse a free-form URL, credential reference or local file. */
public final class ProfileTest {
    private static Endpoint endpoint(String host, String path) {
        return new Endpoint("http", host, 443, path, 1000, "test", "canary");
    }

    private static void invalid(String host, String path) {
        try {
            endpoint(host, path);
            throw new AssertionError("invalid profile accepted");
        } catch (IllegalArgumentException expected) {
            if (expected.toString().contains("canary")) throw new AssertionError();
        }
    }

    public static void main(String[] args) throws Exception {
        for (String host : List.of("169.254.169.254", "0.0.0.0", "127.1", "localhost",
                "127.0.0.2", "kubernetes.default.svc", "[::1]", "0x7f.0x0.0x0.0x1",
                "good.invalid@evil.invalid", "metadata.google.internal", "1.2.3.4", "1.1.1.1.",
                "example.org:443", "example.org#fragment", "x\n.com")) invalid(host, "/");
        for (String path : List.of("//host", "/a/..", "/a/./b", "/a%2fb", "/x?token=foo",
                "file:etc", "/{{foo}}", "/a\\b", "/..\n", "/a//b")) invalid("example.org", path);
        for (String host : List.of("example.org", "10.1.0.2", "192.168.10.5", "172.20.2.8", "127.0.0.1")) {
            Endpoint value = endpoint(host, "/store/a.json");
            if (value.toString().contains("canary") || value.toString().contains(host)) throw new AssertionError();
        }
        var job = new Job("id", 1, "id", "item", "http", "a".repeat(64), false, 1);
        byte[] content = {42};
        if (!Samples.of(job, content).identity().equals(Samples.of(job, content).identity())) {
            throw new AssertionError();
        }
        try {
            Samples.of(job, new byte[2]);
            throw new AssertionError();
        } catch (Rejected expected) {
            // Expected quota rejection.
        }
    }
}

package galadril.acquisition;

import java.io.IOException;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.util.Arrays;
import java.util.List;

/** Exercise real encrypted read-only sessions using isolated disposable fixtures. */
public final class Clients {
    private static final String PASSWORD = "fixture-only";

    private static Job job(String driver, String selection, int limit) {
        return new Job("id", 1, "id", selection, driver, "a".repeat(64), false, limit);
    }

    private static Endpoint postgres(String password) {
        return new Endpoint("sql", "127.0.0.1", 15432, "/postgres", 5000, "reader", password);
    }

    private static Endpoint sftp(String key, String file) {
        return new Endpoint("sftp", "127.0.0.1", 10022, "/data/" + file, 5000, "reader", key + ":" + PASSWORD);
    }

    private static void fails(Job job, Endpoint endpoint, Class<? extends IOException> kind) throws Exception {
        try {
            Storage.read(job, endpoint);
            throw new AssertionError("unexpected read");
        } catch (IOException expected) {
            if (expected.getClass() != kind || expected.getCause() != null
                    || expected.toString().contains(PASSWORD)) throw new AssertionError("error contract");
        }
    }

    public static void main(String[] args) throws Exception {
        Job sql = job("sql", "item", 4);
        Job ssh = job("sftp", "item", 4);
        String key = Files.readString(Path.of(args[0])).split(" ")[1];
        String wrong = Files.readString(Path.of(args[1])).split(" ")[1];
        if (args.length == 4) {
            var trusted = KeyStore.getInstance("PKCS12");
            trusted.load(null);
            try (var in = Files.newInputStream(Path.of(args[2]));
                    var out = Files.newOutputStream(Path.of(args[3]))) {
                trusted.setCertificateEntry("fixture", CertificateFactory.getInstance("X.509").generateCertificate(in));
                trusted.store(out, "changeit".toCharArray());
            }
            fails(sql, postgres(PASSWORD), IOException.class);
            return;
        }
        // Even an ambient JVM proxy must never receive traffic for an operator-pinned source.
        ProxySelector.setDefault(new ProxySelector() {
            @Override public List<Proxy> select(URI uri) {
                if (uri.getScheme().equals("socket")) throw new AssertionError("ambient socket selector");
                return List.of(Proxy.NO_PROXY);
            }

            @Override public void connectFailed(URI uri, SocketAddress address, IOException failure) {
                throw new AssertionError("ambient proxy");
            }
        });
        Observation first = Storage.read(sql, postgres(PASSWORD));
        fails(sql, postgres("incorrect"), IOException.class);
        fails(sql, new Endpoint("sql", "127.0.0.1", 15432, "/postgres", 5000, "weak", PASSWORD), IOException.class);
        fails(job("sql", "item", 3), postgres(PASSWORD), Rejected.class);
        fails(job("sql", "duplicate", 4), postgres(PASSWORD), Rejected.class);
        fails(job("sql", "missing", 4), postgres(PASSWORD), Absent.class);
        fails(ssh, sftp(wrong, "item"), IOException.class);
        fails(ssh, sftp(key, "link"), Rejected.class);
        fails(ssh, sftp(key, "missing"), Absent.class);
        fails(job("sftp", "item", 3), sftp(key, "item"), Rejected.class);
        Observation second = Storage.read(ssh, sftp(key, "item"));
        if (!Arrays.equals(first.content(), new byte[] {0, 1, 2, -1})
                || !Arrays.equals(first.content(), second.content())
                || !first.identity().equals(second.identity())) {
            throw new AssertionError("byte mismatch");
        }
    }
}

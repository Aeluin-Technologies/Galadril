package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicInteger;

/** The public-object transport may send only an anonymous GET for the exact mounted object. */
public final class StorageTest {
    private static Job job(String driver, String token) {
        return new Job("id", 1, "id", "item", driver, token, false, 4);
    }

    private static Endpoint endpoint(String driver, int port, String path, String username, String credential) {
        return new Endpoint(driver, "127.0.0.1", port, path, 3000, username, credential);
    }

    private static void rejected(Job job, Endpoint endpoint) throws IOException {
        try {
            Storage.read(job, endpoint);
            throw new AssertionError("invalid profile accepted");
        } catch (Rejected expected) {
            if (expected.getCause() != null) throw new AssertionError();
        }
    }

    public static void main(String[] args) throws IOException {
        String token = "b".repeat(64);
        Job object = job("aws2-s3", token);
        byte[] content = {0, 1, 2, -1};
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        var calls = new AtomicInteger();
        server.createContext("/", exchange -> {
            try (exchange) {
                calls.incrementAndGet();
                if (!exchange.getRequestMethod().equals("GET")
                        || !exchange.getRequestURI().toASCIIString().equals("/bucket/object")
                        || exchange.getRequestHeaders().containsKey("Authorization")) {
                    exchange.sendResponseHeaders(403, -1);
                } else {
                    exchange.sendResponseHeaders(200, content.length);
                    exchange.getResponseBody().write(content);
                }
            }
        });
        server.start();
        try {
            int port = server.getAddress().getPort();
            Endpoint source = endpoint("aws2-s3", port, "/bucket/object", "", "");
            rejected(job("aws2-s3", ""), source);
            rejected(job("sql", token), source);
            rejected(object, endpoint("aws2-s3", port, "/bucket/object", "", "canary"));
            rejected(object, endpoint("aws2-s3", port, "/", "", ""));
            rejected(job("sftp", token), endpoint("sftp", port, "/item", "reader", "canary"));
            rejected(job("sql", token), endpoint("sql", port, "/db/table", "reader", "canary"));
            rejected(job("sql", token), endpoint("sql", port, "/db", "reader", ""));
            rejected(job("other", token), endpoint("other", port, "/item", "", ""));
            Observation result = Storage.read(object, source);
            if (!Arrays.equals(content, result.content()) || calls.get() != 1
                    || !Samples.of(object, content).identity().equals(result.identity())) {
                throw new AssertionError("unexpected storage snapshot");
            }
        } finally {
            server.stop(0);
        }
    }
}

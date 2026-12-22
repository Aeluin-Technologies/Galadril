package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import org.apache.camel.impl.DefaultCamelContext;

/** Private JVM route exercise. Synthetic control has no Gateway access or settlement authority. */
public final class Replay {
    private static final String PROFILE = """
            {"worker":"bench","gateway":"http://127.0.0.1:8081","profiles":[
            {"connection":"local","selection":"%s","driver":"%s","host":"127.0.0.1",
             "port":%d,"path":"%s","timeoutMillis":5000,"username":"%s",
             "credential":"%s","maxBytes":8388608}]}""";

    private Replay() {}

    private static String token() {
        var bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    static void dispatch(DefaultCamelContext context, byte[] payload, String driver,
                         int port, String path, String credential) throws Exception {
        dispatch(context, payload, driver, port, path, credential, "item");
    }

    private static void dispatch(DefaultCamelContext context, byte[] payload, String driver,
                                 int port, String path, String credential, String selection) throws Exception {
        String username = driver.equals("sql") || driver.equals("sftp") ? "reader" : "";
        byte[] profile = PROFILE.formatted(selection, driver, port, path, username, credential)
                .getBytes(StandardCharsets.UTF_8);
        var family = driver.equals("paho-mqtt5") || driver.equals("opcua") ? "industrial" : "infrastructure";
        var lease = new Job("sample", 1, "local", selection, driver, token(), false, payload.length, family);
        var hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(payload));
        Control fixture = new Control() {
            @Override public List<Job> poll() { return List.of(lease); }
            @Override public void finish(Job job, String outcome, Observation result) throws IOException {
                if (job != lease || !"success".equals(outcome) || !hash.equals(result.identity())
                        || !Arrays.equals(payload, result.content())) {
                    throw new IOException("read does not match the source snapshot");
                }
            }
        };
        try (var worker = new Worker(Profiles.parse(profile), fixture, System::nanoTime, () -> {});
             var routes = new Routes(context, worker)) {
            var job = worker.poll().getFirst();
            long start = System.nanoTime();
            Observation observed = routes.acquire(job);
            long elapsed = System.nanoTime() - start;
            worker.finish(job, "success", observed);
            System.out.printf("scope=fixture driver=%s bytes=%d read_ns=%d sha256=%s%n",
                    driver, observed.size(), elapsed, hash);
        }
    }

    private static void web(DefaultCamelContext context, byte[] payload, String driver, String selection)
            throws Exception {
        boolean anonymous = driver.equals("aws2-s3");
        String bearer = anonymous ? "" : token();
        String path = anonymous ? "/bucket/snapshot.csv" : "/snapshot.csv";
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext(path, request -> {
            try (request) {
                var auth = request.getRequestHeaders().get("Authorization");
                boolean authorized = anonymous ? auth == null : List.of("Bearer " + bearer).equals(auth);
                if (!authorized || !"GET".equals(request.getRequestMethod())
                        || !path.equals(request.getRequestURI().toASCIIString())) {
                    request.sendResponseHeaders(403, -1);
                    return;
                }
                request.sendResponseHeaders(200, payload.length);
                request.getResponseBody().write(payload);
            }
        });
        server.start();
        try {
            dispatch(context, payload, driver, server.getAddress().getPort(), path, bearer, selection);
        } finally {
            server.stop(0);
        }
    }

    private static void rejectInvalidSnapshot(byte[] payload) throws Exception {
        try {
            Retained.deliver(payload, port -> {
                throw new AssertionError("invalid MQTT payload reached the listener");
            });
            throw new AssertionError("invalid MQTT payload accepted");
        } catch (IllegalArgumentException expected) {
            // The retained peer must enforce the quota before binding a socket.
        }
    }

    /** Read one isolated projection. Print only timings and the input digest. */
    public static void main(String[] args) throws Exception {
        boolean collector = args.length == 2 && args[0].equals("--opcua") && args[1].matches("x(0|[1-9][0-9]{0,8})");
        byte[] payload;
        if (args.length == 0 || collector) {
            payload = System.in.readNBytes(Retained.MAX_SNAPSHOT_BYTES + 1);
        } else if (List.of(args).equals(List.of("--fixture"))) {
            rejectInvalidSnapshot(new byte[0]);
            rejectInvalidSnapshot(new byte[8_388_609]);
            var csv = new StringBuilder("\"index\",\"timestamp\",\"x0\"\n");
            for (int i = 0; i < 32; i++) csv.append("\"%d\",\"%d\",\"0.300\"\n".formatted(i, i));
            payload = csv.toString().getBytes(StandardCharsets.UTF_8);
        } else {
            throw new IllegalArgumentException("unexpected options");
        }
        if (payload.length < 1 || payload.length > Retained.MAX_SNAPSHOT_BYTES) throw new IOException("invalid snapshot size");
        try (var context = new DefaultCamelContext()) {
            context.start();
            if (collector) {
                if (payload.length > 1024) throw new IOException("collector quota");
                web(context, payload, "opcua", args[1]);
                return;
            }
            if (args.length > 0) {
                byte[] sample = """
                        {"driver":"opcua","operation":"read-value-good","channel":"x0","sequence":1,"value":7}
                        """.getBytes(StandardCharsets.UTF_8);
                web(context, sample, "opcua", "x0");
            }
            web(context, payload, "http", "item");
            web(context, payload, "aws2-s3", "item");
            Retained.deliver(payload, port -> dispatch(context, payload, "paho-mqtt5", port,
                    "/" + Retained.TOPIC, ""));
        }
    }
}

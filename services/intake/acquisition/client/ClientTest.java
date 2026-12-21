package galadril.acquisition;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Random;
import java.util.concurrent.atomic.AtomicInteger;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Independent loopback peer for the acquisition wire protocol. */
public final class ClientTest {
    private static final String TOKEN = "0123456789abcdef".repeat(4);
    private static final String JOB = """
            {"id":"source","version":1,"connection":"account","selection":"item","driver":"file",
            "token":"%s","probe":false,"maxBytes":5,"family":"infrastructure"}""".formatted(TOKEN);
    private static final String LIST = "[" + JOB + "]";
    private static final String VERSION = "galadril.acquisition.v1";
    private static final AtomicInteger REQUESTS = new AtomicInteger();

    private ClientTest() {}

    private static byte[] key() {
        return HexFormat.of().parseHex(TOKEN);
    }

    private static String tag(String... fields) throws GeneralSecurityException {
        var mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key(), "HmacSHA256"));
        return HexFormat.of().formatHex(mac.doFinal(String.join("\n", fields).getBytes(StandardCharsets.US_ASCII)));
    }

    private static String hash(byte[] body) throws GeneralSecurityException {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(body));
    }

    private interface Operation {
        void run() throws IOException;
    }

    private static void denied(Operation operation) throws IOException {
        try {
            operation.run();
            throw new AssertionError("invalid input accepted");
        } catch (IOException expected) {
            if (expected.getCause() != null || expected.getMessage().contains(TOKEN)) {
                throw new AssertionError("sensitive diagnostics");
            }
        }
    }

    private static void respond(HttpExchange exchange) throws IOException {
        try (exchange) {
            var headers = exchange.getRequestHeaders();
            String path = exchange.getRequestURI().getPath();
            byte[] body = exchange.getRequestBody().readAllBytes();
            String receipt = headers.getFirst("x-acquisition-receipt");
            String proof = tag(VERSION, "POST", path, "worker", headers.getFirst("x-acquisition-replica"),
                    headers.getFirst("x-acquisition-time"), headers.getFirst("x-acquisition-nonce"), receipt, hash(body));
            if (!proof.equals(headers.getFirst("x-acquisition-proof"))
                    || !"worker".equals(headers.getFirst("x-acquisition-worker"))
                    || !"POST".equals(exchange.getRequestMethod())) return;
            int request = REQUESTS.getAndIncrement();
            if (request == 1) {
                String details = new String(Base64.getUrlDecoder().decode(receipt), StandardCharsets.UTF_8);
                if (!path.equals("/internal/acquisition/finish") || !details.contains(TOKEN)
                        || !details.contains("success") || !MessageDigest.isEqual(body, new byte[]{1, 2})) return;
            } else if (!path.equals("/internal/acquisition/poll") || !receipt.equals("-") || body.length != 0) return;
            byte[] reply = switch (request) {
                case 1 -> new byte[0];
                case 2 -> "[]".getBytes(StandardCharsets.UTF_8);
                case 3 -> new byte[65537];
                default -> LIST.getBytes(StandardCharsets.UTF_8);
            };
            var output = exchange.getResponseHeaders();
            String signature = tag(VERSION, "200", proof, hash(reply));
            output.add("x-acquisition-proof", request == 2 ? TOKEN : signature);
            if (request == 4) output.add("x-acquisition-proof", signature);
            if (request == 5) output.add("Location", "/internal/acquisition/poll");
            exchange.sendResponseHeaders(request == 5 ? 302 : 200, reply.length);
            exchange.getResponseBody().write(reply);
        } catch (GeneralSecurityException error) {
            throw new AssertionError(error);
        }
    }

    private static void receipts() throws Exception {
        var job = Assignments.read(LIST.getBytes(StandardCharsets.UTF_8)).getFirst();
        var probe = new Job("source", 1, "account", "item", "file", TOKEN, true, 5);
        var capture = new Observation(TOKEN, new byte[]{1, 2});
        for (String outcome : List.of("absent", "retry", "rejected", "error", "success")) {
            String encoded = Assignments.receipt(probe, outcome, null);
            String expected = "{\"id\":\"source\",\"version\":1,\"token\":\"" + TOKEN
                    + "\",\"outcome\":\"" + outcome + "\",\"identity\":null}";
            if (!new String(Base64.getUrlDecoder().decode(encoded), StandardCharsets.UTF_8).equals(expected)) {
                throw new AssertionError("incorrect probe settlement");
            }
            denied(() -> Assignments.receipt(probe, outcome, capture));
        }
        denied(() -> Assignments.receipt(job, "other", null));
        denied(() -> Assignments.receipt(job, "success", new Observation(TOKEN, new byte[6])));
        String details = Assignments.receipt(job, "success", capture);
        String signature = tag(VERSION, "POST", "/internal/acquisition/finish", "worker", "replica", "1700000000",
                "0".repeat(64), details, hash(capture.content()));
        if (!signature.equals("a27bdf45be2d38cc28e6076f729147ef403494bd2368a8c5a47b2ed1ea11bb09")) {
            throw new AssertionError("finish wire format changed");
        }
    }

    /** Mutate an otherwise well-formed assignment at every byte boundary, including UTF-8 errors. */
    private static void fuzzAssignments() throws IOException {
        var random = new Random(0x5EED);
        byte[] source = LIST.getBytes(StandardCharsets.UTF_8);
        for (int position = 0; position < source.length; position++) {
            byte[] truncated = java.util.Arrays.copyOf(source, position);
            denied(() -> Assignments.read(truncated));
            for (int attempt = 0; attempt < 16; attempt++) {
                byte[] input = source.clone();
                input[position] = (byte) random.nextInt(256);
                try {
                    List<Job> jobs = Assignments.read(input);
                    if (jobs.size() != 1 || jobs.getFirst().token().length() != 64
                            || !jobs.toString().equals("[Job[redacted]]")) {
                        throw new AssertionError("assignment invariant");
                    }
                } catch (IOException malformed) {
                    if (malformed.getCause() != null
                            || !"invalid acquisition message".equals(malformed.getMessage())) {
                        throw new AssertionError("unredacted assignment error");
                    }
                }
            }
        }
    }

    /** Exercise the protocol with valid, malformed and ambiguous inputs. */
    public static void main(String[] args) throws Exception {
        receipts();
        fuzzAssignments();
        String vector = tag(VERSION, "POST", "/internal/acquisition/poll", "worker", "replica", "1700000000",
                "0".repeat(64), "-", hash(new byte[0]));
        String reply = tag(VERSION, "200", vector, hash("[]".getBytes(StandardCharsets.US_ASCII)));
        if (!vector.equals("3a941bcb11cf68f227fbd733c3b074183e1e2c649ed10214f59d2a90f7115c0a")
                || !reply.equals("f95539a270c4116f1597ea2b40cf1ba95e62c3fef9c775e6e31ea166414fa768")) {
            throw new AssertionError("poll wire format changed");
        }
        for (String endpoint : List.of("http://gateway:80", "https://gateway", "https://gateway:443/",
                "https://a@gateway:443", "https://gateway:443?x", "https://gateway:443#x", "http://localhost:80")) {
            denied(() -> new GatewayControl(endpoint, "worker", key()).close());
        }
        for (String host : List.of("169.254.169.254", "0.0.0.0", "127.0.0.2", "[::1]", "[fe80::1]",
                "metadata.google.internal", "localhost", "jobs.localhost", "jobs.example.org.",
                "jobs.example.org:443@" + TOKEN + ".example.org")) {
            denied(() -> new GatewayControl("https://" + host + ":443", "worker", key()).close());
        }
        new GatewayControl("https://jobs.example.org:8443", "worker", key()).close();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext("/internal/acquisition/", ClientTest::respond);
        server.start();
        try (var client = new GatewayControl("http://127.0.0.1:" + server.getAddress().getPort(), "worker", key())) {
            var jobs = client.poll();
            if (jobs.size() != 1) throw new AssertionError("missing assignment");
            Job job = jobs.getFirst();
            var observation = new Observation(TOKEN, new byte[]{1, 2});
            denied(() -> client.finish(job, "retry", observation));
            denied(() -> client.finish(job, "success", null));
            client.finish(job, "success", observation);
            for (int i = 0; i < 4; i++) denied(client::poll);
            if (REQUESTS.get() != 6) throw new AssertionError("unexpected network operation");
        } finally {
            server.stop(0);
        }
        for (String value : List.of("null", LIST + "[]", LIST.replace("1,", "\"1\","),
                LIST.replace("false", "0"), LIST.replace("5,", "5.0,"),
                LIST.replace("\"id\":", "\"id\":\"bad\",\"id\":"), LIST.replace("\"id\":", "\"extra\":1,\"id\":"),
                "[" + JOB + "," + JOB + "]", "[" + JOB + "," + JOB.replace("source", "second") + "]")) {
            denied(() -> Assignments.read(value.getBytes(StandardCharsets.UTF_8)));
        }
    }
}

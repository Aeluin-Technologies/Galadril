package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;

/** Synthetic, operator-scoped metadata from the edge. */
public final class EdgeTest {
    private static final String HASH = "a".repeat(64);
    private static final String PATH = """
            {"name":"lab","online":true,"onlineTime":"2026-03-01T10:00:00Z",
             "source":{"type":"rtspSource","id":"private"},"readers":[{"id":"private"}],
             "inboundBytes":42,"confName":"private","query":"secret"}
            """;
    private static final String IMAGE = """
            {"name":"lab","captured":123,"sha256":"%s","bytes":64000,"media_type":"image/jpeg"}
            """.formatted(HASH);
    private static final String REPORT = """
            {"name":"lab","report":"%s","assignment":"%s","captured":123,
             "timestamp_ns":9876543210,"observation":-12,"score":667,"event":true}
            """.formatted(HASH, "b".repeat(64));

    private static Job job(String driver) {
        return new Job("id", 1, "feed", "lab", driver, HASH, false, 8192, "edge");
    }

    private static String project(String driver, String input) throws IOException {
        return new String(Edge.project(job(driver), input.getBytes(StandardCharsets.UTF_8)),
                StandardCharsets.UTF_8);
    }

    private static void invalid(String driver, String input) throws IOException {
        try {
            project(driver, input);
            throw new AssertionError("Invalid metadata accepted");
        } catch (Rejected expected) {
            if (expected.getCause() != null) throw new AssertionError("Private detail");
        }
    }

    private static void exchange(String driver, String path, String input) throws IOException {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext(path, request -> {
            try (request) {
                if (!request.getRequestMethod().equals("GET") || !request.getRequestURI().toString().equals(path)
                        || !"Bearer fixture".equals(request.getRequestHeaders().getFirst("Authorization"))) {
                    request.sendResponseHeaders(403, -1);
                    return;
                }
                byte[] body = input.getBytes(StandardCharsets.UTF_8);
                request.sendResponseHeaders(200, body.length);
                request.getResponseBody().write(body);
            }
        });
        server.start();
        try {
            Endpoint endpoint = new Endpoint(driver, "127.0.0.1", server.getAddress().getPort(),
                    path, 3000, "", "fixture");
            Observation actual = Edge.read(job(driver), endpoint);
            byte[] expected = project(driver, input).getBytes(StandardCharsets.UTF_8);
            if (!Arrays.equals(actual.content(), expected)
                    || !actual.identity().equals(Edge.read(job(driver), endpoint).identity())) {
                throw new AssertionError("Unexpected capture");
            }
        } finally {
            server.stop(0);
        }
    }

    public static void main(String[] args) throws Exception {
        for (String driver : List.of("mediamtx", "rtsp")) {
            exchange(driver, "/v3/paths/get/lab", PATH);
            String result = project(driver, PATH);
            if (result.contains("private") || result.contains("secret")
                    || !result.contains("\"inboundBytes\":42")) throw new AssertionError("Unsafe metadata");
            if (!result.equals(project(driver, PATH.replace("private", "different")))) {
                throw new AssertionError("Unstable identity");
            }
            invalid(driver, PATH.replace("lab", "other"));
            invalid(driver, PATH.replace("42", "-1"));
            invalid(driver, PATH.replace("2026", "invalid"));
            invalid(driver, PATH.replace("true", "1"));
            invalid(driver, PATH.replace("42", "9223372036854775808"));
            invalid(driver, PATH.replace("42", "42,\"inboundBytes\":0"));
            try {
                project(driver, PATH.replace("true", "false"));
                throw new AssertionError("Offline path published");
            } catch (Absent expected) {
                if (expected.getCause() != null) throw new AssertionError();
            }
        }
        exchange("camera", "/captures/lab", IMAGE);
        exchange("ringil", "/accepted/lab", REPORT);
        invalid("rtsp", PATH.replace("rtspSource", "rtmpSource"));
        invalid("other", PATH);
        if (!project("camera", IMAGE).contains(HASH)) throw new AssertionError();
        if (!project("ringil", REPORT).contains(HASH)) throw new AssertionError();
        invalid("camera", IMAGE.replace("jpeg", "svg+xml"));
        invalid("camera", IMAGE.replace("64000", "1.5"));
        invalid("camera", IMAGE.replace("123", "0"));
        invalid("camera", IMAGE.replace("123", "123,\"url\":\"https://private.invalid\""));
        invalid("ringil", REPORT.replace("123", "123,\"raw\":\"private\""));
        invalid("ringil", REPORT + " ".repeat(8192));
        invalid("camera", IMAGE.replace(HASH, "https://private.invalid/image"));
        invalid("ringil", REPORT.replace("true", "\"yes\""));
        invalid("ringil", REPORT.replace("-12", "2147483648"));
        invalid("ringil", REPORT.replace("lab", "foreign"));
        for (int i = 0; i < HASH.length(); i++) {
            String bad = HASH.substring(0, i) + "X" + HASH.substring(i + 1);
            invalid("camera", IMAGE.replace(HASH, bad));
            invalid("ringil", REPORT.replace(HASH, bad));
        }
    }
}

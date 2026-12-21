package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Map;

/** HTTP bridge and pre-I/O denial scenarios for an isolated worker. */
public final class IndustrialTest {
    private IndustrialTest() {}

    public static void main(String[] args) throws IOException {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        var operations = Map.of("modbus", "read-input-register", "coap", "get-content",
                "opcua", "read-value-good", "plc4x", "read-ok");
        try {
            server.start();
            for (var entry : operations.entrySet()) {
                var job = lease(entry.getKey());
                String path = "/" + job.driver();
                byte[] frame = ("{\"driver\":\"" + job.driver() + "\",\"operation\":\"" + entry.getValue()
                        + "\",\"channel\":\"temperature\",\"sequence\":44,\"value\":25}")
                        .getBytes(StandardCharsets.UTF_8);
                server.createContext(path, request -> {
                    try (request) {
                        if (!request.getRequestMethod().equals("GET")) {
                            request.sendResponseHeaders(405, -1);
                            return;
                        }
                        request.sendResponseHeaders(200, frame.length);
                        request.getResponseBody().write(frame);
                    }
                });
                var endpoint = new Endpoint(job.driver(), "127.0.0.1", server.getAddress().getPort(),
                        path, 3000, "", "");
                denied(new Job(job.id(), 1, job.connection(), job.selection(), job.driver(),
                        job.token(), false, 1024, "edge"), endpoint);
                denied(new Job(job.id(), 1, job.connection(), job.selection(), job.driver(),
                        "", false, 1024, "industrial"), endpoint);
                var first = Industrial.read(job, endpoint);
                if (!Arrays.equals(frame, first.content())
                        || !first.identity().equals(Industrial.read(job, endpoint).identity())) {
                    throw new AssertionError("Unstable observation");
                }
            }
        } finally {
            server.stop(0);
        }

        denied(lease("tcp"), new Endpoint("tcp", "10.0.0.1", 5050, "/receive", 100, "", ""));
        denied(lease("tcp"), new Endpoint("tcp", "127.0.0.1", 5050, "/receive", 100, "", "sample"));
        denied(lease("tcp"), new Endpoint("tcp", "127.0.0.1", 5050, "/write", 100, "", ""));
        denied(lease("udp"), new Endpoint("tcp", "127.0.0.1", 5050, "/receive", 100, "", ""));
        denied(lease("unknown"), new Endpoint("unknown", "127.0.0.1", 5050, "/", 100, "", ""));
        for (String port : new String[] {"0", "80", "05000", "5050", "65536", "99999999999", "abc"}) {
            denied(lease("udp"), new Endpoint("udp", "127.0.0.1", 5050, "/receive/" + port, 100, "", ""));
        }
    }

    private static Job lease(String driver) {
        return new Job("sample", 1, "station", "temperature", driver, "a".repeat(64),
                false, 1024, "industrial");
    }

    private static void denied(Job job, Endpoint endpoint) throws IOException {
        try {
            Industrial.read(job, endpoint);
            throw new AssertionError("Unauthorized profile accepted");
        } catch (Rejected expected) {
            if (expected.getCause() != null) throw new AssertionError("External error retained");
        }
    }
}

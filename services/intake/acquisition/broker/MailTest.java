package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;

/** A read-only message snapshot from a loopback operator relay. */
public final class MailTest {
    private static void exchange(String body, boolean accepted) throws Exception {
        byte[] raw = body.getBytes(StandardCharsets.US_ASCII);
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext("/latest", request -> {
            try (request) {
                if (!request.getRequestMethod().equals("GET")) {
                    request.sendResponseHeaders(405, -1);
                    return;
                }
                request.sendResponseHeaders(200, raw.length);
                request.getResponseBody().write(raw);
            }
        });
        server.start();
        try {
            var endpoint = new Endpoint("mail", "127.0.0.1", server.getAddress().getPort(),
                    "/latest", 3000, "", "");
            var job = new Job("sample", 1, "profile", "one", "mail", "b".repeat(64), true, 4096);
            if (!Arrays.equals(raw, Broker.read(job, endpoint).content()) || !accepted) {
                throw new AssertionError("incorrect message snapshot");
            }
        } catch (Rejected invalid) {
            if (accepted) throw new AssertionError("valid message rejected");
        } finally {
            server.stop(0);
        }
    }

    /** Test message framing without following any embedded references. */
    public static void main(String[] args) throws Exception {
        exchange("From: a@example.invalid\r\nDate: Tue, 16 Nov 2021 10:00:00 +0000\r\n"
                + "Content-Type: text/plain\r\n\r\nhttps://invalid.invalid\r\n", true);
        for (String body : List.of("not a message", "From: x\n\nbody", "No colon\r\n\r\nbody",
                "From: a\u0000b\r\n\r\nbody", "\r\n\r\nbody")) {
            exchange(body, false);
        }
    }
}

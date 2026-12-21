package galadril.acquisition;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Isolated HTTP/1.1 and RFC 6455 peers, including partial, oversized and stalled replies. */
public final class TransportTest {
    private static void require(boolean valid) {
        if (!valid) throw new AssertionError("web transport");
    }

    private static void simulate(Socket socket, String response, byte[] payload) throws Exception {
        socket.setSoTimeout(3000);
        var input = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.US_ASCII));
        require("GET /snapshot HTTP/1.1".equals(input.readLine()));
        String key = null;
        int auth = 0;
        for (String line; !(line = input.readLine()).isEmpty();) {
            String name = line.substring(0, line.indexOf(':'));
            if (name.equalsIgnoreCase("Sec-WebSocket-Key")) key = line.substring(name.length() + 1).trim();
            if (name.equalsIgnoreCase("Authorization")) {
                require(line.endsWith("Bearer fixture"));
                auth++;
            }
            require(!name.equalsIgnoreCase("Cookie"));
        }
        require(auth == 1);
        var out = socket.getOutputStream();
        boolean upgrade = response.equals("upgrade");
        if (upgrade) {
            require(key != null);
            String challenge = key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
            byte[] accept = MessageDigest.getInstance("SHA-1").digest(challenge.getBytes(StandardCharsets.US_ASCII));
            response = "101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: "
                    + Base64.getEncoder().encodeToString(accept);
        }
        out.write(("HTTP/1.1 " + response + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        out.write(payload);
        out.flush();
        // A push source stays open until the one-item reader releases the connection.
        // Closing here races the client's switch from HTTP to WebSocket framing.
        if (upgrade) require(input.read() == -1);
        if (response.contains("X-Stall")) Thread.sleep(700);
    }

    private static void check(String driver, String headers, byte[] body, byte[] expected) throws Exception {
        var job = new Job("id", 1, "id", "item", driver, "a".repeat(64), false, 3);
        try (var server = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"));
             var executor = Executors.newSingleThreadExecutor()) {
            server.setSoTimeout(4000);
            var peer = executor.submit(() -> {
                try (var socket = server.accept()) {
                    simulate(socket, headers, body);
                }
                return true;
            });
            var endpoint = new Endpoint(driver, "127.0.0.1", server.getLocalPort(), "/snapshot",
                    headers.contains("X-Stall") ? 300 : 3000, "", "fixture");
            try {
                Observation item = Web.read(job, endpoint);
                require(expected != null && Arrays.equals(expected, item.content()));
            } catch (IOException failure) {
                require(expected == null && failure.getCause() == null);
                require(!failure.toString().contains("fixture"));
                if (headers.startsWith("204")) require(failure instanceof Absent);
                if (headers.startsWith("302") || headers.startsWith("206")
                        || headers.contains("Encoding: gzip") || headers.contains("Length: 4")
                        || headers.contains("chunked") || headers.equals("upgrade")) {
                    require(failure instanceof Rejected);
                }
            }
            require(peer.get(5, TimeUnit.SECONDS));
        }
    }

    public static void main(String[] args) throws Exception {
        byte[] abc = {'a', 'b', 'c'};
        for (String driver : new String[] {"http", "rest", "openapi"}) {
            check(driver, "200 OK\r\nContent-Length: 3", abc, abc);
        }
        check("http", "302 Found\r\nLocation: /rogue", abc, null);
        check("http", "204 No Content", new byte[0], null);
        check("http", "206 Partial Content", abc, null);
        check("http", "200 OK\r\nContent-Encoding: gzip", abc, null);
        check("http", "200 OK\r\nContent-Length: 3", new byte[1], null);
        check("http", "200 OK\r\nContent-Length: 4", new byte[4], null);
        String chunked = "200 OK\r\nTransfer-Encoding: chunked";
        check("http", chunked, "1\r\na\r\n2\r\nbc\r\n0\r\n\r\n".getBytes(StandardCharsets.US_ASCII), abc);
        check("http", chunked, "2\r\nab\r\n2\r\ncd\r\n0\r\n\r\n".getBytes(StandardCharsets.US_ASCII), null);
        check("http", "200 OK\r\nX-Stall: true", abc, null);
        check("websocket", "upgrade", new byte[] {1, 1, 'a', -128, 2, 'b', 'c'}, abc);
        check("websocket", "upgrade", new byte[] {-126, 3, 'a', 'b', 'c'}, abc);
        check("websocket", "upgrade", new byte[] {-126, 4, 'a', 'b', 'c', 'd'}, null);
        check("websocket", "upgrade", new byte[] {-127, 4, -61, -87, -61, -87}, null);
    }
}

package galadril.acquisition;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.SocketTimeoutException;
import java.util.Arrays;
import java.util.Random;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Isolated peers exercise stream fragmentation, datagram boundaries and source filtering. */
public final class PassiveTest {
    private PassiveTest() {}

    public static void main(String[] args) throws Exception {
        var local = InetAddress.getByAddress(new byte[] {127, 0, 0, 1});
        var random = new Random(7331);
        for (int length : new int[] {0, 1, 7, 8, 9, 63, 64, 65, 4097}) {
            byte[] payload = new byte[length];
            random.nextBytes(payload);
            stream(local, payload);
            datagram(local, payload);
        }
        try (var socket = new DatagramSocket(0, local)) {
            int port = socket.getLocalPort();
            socket.close();
            try {
                Passive.udp(1025, port, 64, 100);
                throw new AssertionError("Idle receiver must expire");
            } catch (SocketTimeoutException expected) {
                // No peer sent a sample.
            }
        }
        try (var server = new ServerSocket(0, 1, local)) {
            try {
                Passive.tcp(server.getLocalPort(), 64, 100);
                throw new AssertionError("Idle stream must expire");
            } catch (SocketTimeoutException expected) {
                // A TCP handshake alone is insufficient.
            }
        }
    }

    private static void stream(InetAddress local, byte[] payload) throws Exception {
        try (var pool = Executors.newSingleThreadExecutor();
                var server = new ServerSocket(0, 1, local)) {
            server.setSoTimeout(2000);
            var peer = pool.submit(() -> {
                try (var client = server.accept()) {
                    int split = payload.length / 2;
                    client.getOutputStream().write(payload, 0, split);
                    client.getOutputStream().write(payload, split, payload.length - split);
                    client.shutdownOutput();
                    client.setSoTimeout(2000);
                    if (payload.length <= 64 && client.getInputStream().read() != -1) {
                        throw new AssertionError("Unexpected client write");
                    }
                    return true;
                }
            });
            verify(payload, () -> read("tcp", server.getLocalPort(), "/receive"));
            peer.get(3, TimeUnit.SECONDS);
        }
    }

    private static void datagram(InetAddress local, byte[] payload) throws Exception {
        try (var pool = Executors.newSingleThreadExecutor();
                var peer = new DatagramSocket(0, local);
                var other = new DatagramSocket(0, local)) {
            int port;
            try (var reservation = new DatagramSocket(0, local)) {
                port = reservation.getLocalPort();
            }
            var sender = pool.submit(() -> {
                for (int i = 0; i < 80; i++) {
                    other.send(new DatagramPacket(new byte[] {0}, 1, local, port));
                    peer.send(new DatagramPacket(payload, payload.length, local, port));
                    Thread.sleep(5);
                }
                return true;
            });
            try {
                verify(payload, () -> read("udp", peer.getLocalPort(), "/receive/" + port));
            } finally {
                sender.cancel(true);
            }
        }
    }

    private static byte[] read(String driver, int peer, String path) throws IOException {
        var job = new Job("sample", 1, "station", "pressure", driver, "a".repeat(64),
                false, 64, "industrial");
        var endpoint = new Endpoint(driver, "127.0.0.1", peer, path, 1500, "", "");
        return Industrial.read(job, endpoint).content();
    }

    private static void verify(byte[] payload, Read read) throws IOException {
        boolean valid = payload.length > 0 && payload.length <= 64;
        try {
            byte[] bytes = read.receive();
            if (!valid || !Arrays.equals(payload, bytes)) throw new AssertionError("Frame mismatch");
        } catch (Rejected invalid) {
            if (valid) throw invalid;
        }
    }

    @FunctionalInterface
    private interface Read {
        byte[] receive() throws IOException;
    }
}

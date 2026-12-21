package galadril.acquisition;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;

/** One read from an isolated IPv4 sidecar. No commands, proxy, DNS or subsequent polling. */
final class Passive {
    private Passive() {}

    static final class InvalidFrame extends IOException {
        private static final long serialVersionUID = 1L;
    }

    private static InetSocketAddress loopback(int port) throws IOException {
        return new InetSocketAddress(InetAddress.getByAddress(new byte[] {127, 0, 0, 1}), port);
    }

    /** EOF delimits one record. A trickling writer cannot extend the connection deadline. */
    static byte[] tcp(int peer, int limit, int timeout) throws IOException {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeout);
        try (var socket = new Socket(Proxy.NO_PROXY)) {
            socket.connect(loopback(peer), timeout);
            var input = socket.getInputStream();
            byte[] data = new byte[limit + 1];
            int size = 0;
            while (size <= limit) {
                long remaining = deadline - System.nanoTime();
                if (remaining <= 0) throw new SocketTimeoutException();
                socket.setSoTimeout(Math.toIntExact(Math.max(1, TimeUnit.NANOSECONDS.toMillis(remaining))));
                int count = input.read(data, size, data.length - size);
                if (count < 0) {
                    if (size == 0) throw new InvalidFrame();
                    return Arrays.copyOf(data, size);
                }
                size += count;
            }
            throw new InvalidFrame();
        }
    }

    /** Connect filters peers. The extra byte detects truncation at the job quota. */
    static byte[] udp(int peer, int port, int limit, int timeout) throws IOException {
        try (var socket = new DatagramSocket(loopback(port))) {
            var sender = loopback(peer);
            socket.connect(sender);
            socket.setSoTimeout(timeout);
            byte[] data = new byte[Math.min(65_507, limit + 1)];
            var packet = new DatagramPacket(data, data.length);
            socket.receive(packet);
            if (!sender.equals(packet.getSocketAddress()) || packet.getLength() == 0
                    || packet.getLength() > limit) throw new InvalidFrame();
            return Arrays.copyOf(data, packet.getLength());
        }
    }
}

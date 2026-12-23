package galadril.acquisition;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Isolated MQTT 5 retained QoS zero peer for exactly one leased reader. */
final class Retained {
    static final int MAX_SNAPSHOT_BYTES = 8_388_608;
    static final String TOPIC = "station/latest";

    private Retained() {}

    @FunctionalInterface
    interface Read {
        void run(int port) throws Exception;
    }

    private static void require(boolean valid) throws IOException {
        if (!valid) throw new IOException("unexpected MQTT handshake");
    }

    private static DataInputStream packet(DataInputStream wire, int kind) throws IOException {
        require(wire.readUnsignedByte() == kind);
        int size = wire.readUnsignedByte();
        require(size < 128);
        var body = new byte[size];
        wire.readFully(body);
        return new DataInputStream(new ByteArrayInputStream(body));
    }

    private static void publish(Socket socket, byte[] payload) throws IOException {
        socket.setSoTimeout(5000);
        var wire = new DataInputStream(socket.getInputStream());
        var output = new DataOutputStream(socket.getOutputStream());
        var connect = packet(wire, 0x10);
        require("MQTT".equals(connect.readUTF()));
        require(connect.readUnsignedByte() == 5 && connect.readUnsignedByte() == 2);
        output.write(new byte[]{32, 3, 0, 0, 0});
        var subscribe = packet(wire, 0x82);
        int id = subscribe.readUnsignedShort();
        subscribe.skipNBytes(subscribe.readUnsignedByte());
        require(TOPIC.equals(subscribe.readUTF()));
        require(subscribe.readUnsignedByte() == 0 && subscribe.available() == 0);
        output.writeShort(0x9004);
        output.writeShort(id);
        output.writeShort(0);
        output.writeByte(0x31);
        // Remaining length includes the two-byte topic length and zero property length.
        int remaining = Math.addExact(3 + TOPIC.length(), payload.length);
        while (remaining >= 128) {
            output.writeByte((remaining & 127) | 128);
            remaining >>>= 7;
        }
        output.writeByte(remaining);
        output.writeUTF(TOPIC);
        output.writeByte(0);
        output.write(payload);
        output.flush();
        int last = wire.read();
        require(last == -1 || last == 0xe0);
    }

    static void deliver(byte[] payload, Read read) throws Exception {
        if (payload.length < 1 || payload.length > MAX_SNAPSHOT_BYTES) {
            throw new IllegalArgumentException("invalid MQTT snapshot size");
        }
        try (var listener = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"));
             var executor = Executors.newSingleThreadExecutor()) {
            listener.setSoTimeout(5000);
            var peer = executor.submit(() -> {
                try (var socket = listener.accept()) {
                    publish(socket, payload);
                }
                return true;
            });
            read.run(listener.getLocalPort());
            peer.get(6, TimeUnit.SECONDS);
        }
    }
}

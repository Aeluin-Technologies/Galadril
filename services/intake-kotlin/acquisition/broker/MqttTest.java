package galadril.acquisition;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.time.Duration;
import java.util.Arrays;
import java.util.concurrent.Executors;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Loopback MQTT 5 peer for a single clean subscription and retained QoS zero value. */
public final class MqttTest {
    private static final String TOPIC = "station/latest";

    private enum Reply { SNAPSHOT, DENIED, EMPTY, DISCONNECTED }

    private static void verify(boolean valid) {
        if (!valid) throw new AssertionError("MQTT snapshot protocol");
    }

    private static DataInputStream packet(DataInputStream wire, int kind) throws IOException {
        verify(wire.readUnsignedByte() == kind);
        int size = wire.readUnsignedByte();
        verify(size < 128);
        return new DataInputStream(new java.io.ByteArrayInputStream(wire.readNBytes(size)));
    }

    private static void serve(Socket socket, Reply response) throws IOException {
        socket.setSoTimeout(5000);
        var input = new DataInputStream(socket.getInputStream());
        var output = new DataOutputStream(socket.getOutputStream());
        var connect = packet(input, 0x10);
        verify("MQTT".equals(connect.readUTF()));
        verify(connect.readUnsignedByte() == 5 && connect.readUnsignedByte() == 2);
        output.write(new byte[]{32, 3, 0, 0, 0});
        var subscribe = packet(input, 0x82);
        int id = subscribe.readUnsignedShort();
        subscribe.skipNBytes(subscribe.readUnsignedByte());
        verify(TOPIC.equals(subscribe.readUTF()));
        verify(subscribe.readUnsignedByte() == 0 && subscribe.available() == 0);
        output.writeShort(0x9004);
        output.writeShort(id);
        output.writeShort(response == Reply.DENIED ? 0x87 : 0);
        output.flush();
        if (response == Reply.DISCONNECTED) return;
        if (response == Reply.SNAPSHOT) {
            // The first event is live. Only the retained snapshot is eligible.
            output.writeByte(0x30);
            output.writeByte(2 + TOPIC.length() + 1 + 1);
            output.writeUTF(TOPIC);
            output.writeByte(0);
            output.writeByte(19);
            output.writeByte(0x31);
            output.writeByte(2 + TOPIC.length() + 1 + 3);
            output.writeUTF(TOPIC);
            output.writeByte(0);
            output.write(new byte[]{0, -1, 42});
        }
        output.flush();
        int last = input.read();
        verify(last == -1 || last == 0xe0);
    }

    private static void exchange(Reply response, int quota) throws Exception {
        try (var listener = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"));
             var executor = Executors.newSingleThreadExecutor()) {
            listener.setSoTimeout(5000);
            var peer = executor.submit(() -> {
                try (var socket = listener.accept()) {
                    serve(socket, response);
                }
                return true;
            });
            var profile = new Endpoint("paho-mqtt5", "127.0.0.1", listener.getLocalPort(), "/" + TOPIC,
                    2000, "", "");
            var job = new Job("sample", 1, "profile", "one", "paho-mqtt5", "a".repeat(64), true, quota);
            try {
                var item = Broker.read(job, profile);
                verify(response == Reply.SNAPSHOT && quota >= 3 && Arrays.equals(item.content(), new byte[]{0, -1, 42}));
            } catch (Absent absent) {
                if (response != Reply.EMPTY) throw new AssertionError("false absence after SUBACK");
            } catch (Rejected denied) {
                verify(response == Reply.DENIED || quota < 3);
            } catch (IOException unavailable) {
                verify((response == Reply.DENIED || response == Reply.DISCONNECTED)
                        && unavailable.getCause() == null);
            }
            verify(peer.get(5, TimeUnit.SECONDS));
        }
    }

    /** Exercise subscription success, broker refusal and a size violation. */
    public static void main(String[] args) throws Exception {
        var failure = new AtomicReference<Throwable>();
        var workers = new ThreadGroup("snapshot") {
            @Override
            public void uncaughtException(Thread worker, Throwable error) {
                failure.compareAndSet(null, error);
                super.uncaughtException(worker, error);
            }
        };
        var cases = new FutureTask<Void>(() -> {
            exchange(Reply.SNAPSHOT, 3);
            // A denied SUBACK immediately triggers teardown on the waiting caller.
            for (int attempt = 0; attempt < 12; attempt++) exchange(Reply.DENIED, 3);
            exchange(Reply.SNAPSHOT, 2);
            exchange(Reply.EMPTY, 3);
            exchange(Reply.DISCONNECTED, 3);
            return null;
        });
        var caller = new Thread(workers, cases, "reader");
        caller.start();
        caller.join();
        cases.get();
        // Executor termination can precede the JVM retiring the last idle thread.
        var retiring = new Thread[8];
        int count = workers.enumerate(retiring);
        verify(count < retiring.length);
        for (int i = 0; i < count; i++) verify(retiring[i].join(Duration.ofSeconds(1)));
        if (failure.get() != null) throw new AssertionError("MQTT worker failed", failure.get());
        System.out.println("MQTT 5 handshake, retained bytes, denial, quota, absence and disconnect verified");
    }
}

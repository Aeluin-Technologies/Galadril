package galadril.bindings;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** Independent binary fixtures probe the private ABI and process lifecycle. */
public final class ChannelTest {
    private static final byte[] EMPTY = new byte[0];
    private static final byte[] ONE = {1};
    private static final String PARENT =
            "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01";

    private static class Child extends Process {
        private final InputStream input;
        final ByteArrayOutputStream output = new ByteArrayOutputStream() {
            @Override public void close() {
                eof = true;
                if (!ignoreEof) alive = false;
            }
        };
        boolean ignoreEof, eof, killed;
        volatile boolean alive = true;

        Child(InputStream input) { this.input = input; }
        Child(byte[] input) { this(new ByteArrayInputStream(input)); }

        @Override public InputStream getInputStream() { return input; }
        @Override public OutputStream getOutputStream() { return output; }
        @Override public InputStream getErrorStream() { return InputStream.nullInputStream(); }
        @Override public int waitFor() { return exitValue(); }
        @Override public int exitValue() {
            if (alive) throw new IllegalThreadStateException();
            return 0;
        }
        @Override public void destroy() { killed = true; alive = false; }
    }

    private static void verify(boolean passes) {
        if (!passes) throw new AssertionError("ABI mismatch");
    }

    private static byte[] reply(int operation, int status, byte[] payload) {
        return ByteBuffer.allocate(9 + payload.length).putInt(0x49420100 | operation)
                .put((byte) status).putInt(payload.length).put(payload).array();
    }

    private static byte[] fields(String... values) throws IOException {
        var bytes = new ByteArrayOutputStream();
        var out = new DataOutputStream(bytes);
        for (String value : values) {
            var field = value.getBytes(StandardCharsets.UTF_8);
            out.writeInt(field.length);
            out.write(field);
        }
        return bytes.toByteArray();
    }

    private static void reject(int op, byte[] request, byte[] response) throws IOException {
        var process = new Child(response);
        try (var pipe = new Pipe(process, false, 5000)) {
            for (int i = 0; i < 2; i++) {
                try {
                    pipe.exchange(op, request);
                    throw new AssertionError("accepted malformed frame");
                } catch (IOException expected) {
                    verify(!process.alive);
                }
            }
        }
    }

    private static void malformed() throws IOException {
        var valid = reply(4, 0, fields("a", "p", "r", "s"));
        for (int end = 0; end < valid.length; end++) {
            reject(4, EMPTY, Arrays.copyOf(valid, end));
        }
        for (int i = 0; i < 4; i++) {
            var changed = valid.clone();
            changed[i] ^= 1;
            reject(4, EMPTY, changed);
        }
        for (int length : new int[]{-1, 1048577, Integer.MAX_VALUE}) {
            reject(4, EMPTY, ByteBuffer.wrap(valid.clone()).putInt(5, length).array());
            reject(4, EMPTY, ByteBuffer.wrap(valid.clone()).putInt(9, length).array());
        }
        reject(4, EMPTY, reply(4, 0, fields("a", "b", "c", "d", "")));
        reject(4, EMPTY, reply(4, 1, ONE));
        reject(4, EMPTY, reply(4, 3, EMPTY));
        reject(4, EMPTY, reply(4, 4, EMPTY));
        reject(8, EMPTY, reply(8, 2, EMPTY));
        reject(9, EMPTY, reply(9, 0, new byte[]{-1, 0, 0, 0}));
        reject(3, new byte[4], reply(3, 0, new byte[]{0, 0, 0, 1, -1}));
        reject(1, ONE, reply(1, 0, fields("b", "g", "n")));
        reject(3, ONE, reply(3, 2, EMPTY));
        reject(2, new byte[1048577], reply(2, 0, new byte[4]));
        reject(11, ONE, reply(11, 0, EMPTY));
        reject(12, EMPTY, reply(12, 0, EMPTY));
        reject(12, fields("", ""), reply(12, 0, ONE));
        reject(12, fields("", ""), reply(12, 2, EMPTY));
        reject(10, EMPTY, reply(10, 0, fields("a", "p", "r", "s", "raw", "id", "v", "mac")));
    }

    private static void roundTrip() throws IOException {
        var bytes = new ByteArrayOutputStream();
        bytes.write(reply(1, 0, fields("localhost:9092", "g", "notify")));
        bytes.write(reply(2, 0, new byte[]{0, 0, 0, 7}));
        bytes.write(reply(3, 0, fields("a")));
        for (int op = 4; op <= 8; op++) {
            bytes.write(reply(op, 0, fields("a", "p", "r", "é")));
        }
        bytes.write(reply(9, 3, EMPTY));
        bytes.write(reply(10, 0, fields("a", "p", "r", "s", "raw", "id", "\0ÿ", "mac", PARENT, "a=b")));
        bytes.write(reply(4, 2, EMPTY));
        bytes.write(reply(8, 1, EMPTY));
        var process = new Child(bytes.toByteArray());
        try (Channel pipe = new Pipe(process, false, 5000)) {
            var config = pipe.exchange(Channel.CONFIG, EMPTY);
            verify(config.brokers().equals("localhost:9092") && config.group().equals("g")
                    && config.notifications().equals("notify") && config.tenant().isEmpty());
            verify(pipe.exchange(Channel.OPEN, ONE).count() == 7);
            verify(Arrays.equals(process.output.toByteArray(), new byte[]{
                    0x49, 0x42, 1, 1, 0, 0, 0, 0, 0x49, 0x42, 1, 2, 0, 0, 0, 1, 1}));
            verify(pipe.exchange(Channel.INSPECT, new byte[4]).tenant().equals("a"));
            for (int op = 4; op <= 8; op++) {
                var pin = pipe.exchange(op, EMPTY);
                verify(pin.status() == Channel.OK && pin.source().equals("é")
                        && pin.revision().equals("r") && pin.pipeline().equals("p"));
            }
            verify(pipe.exchange(Channel.PREPARE, EMPTY).status() == Channel.INVALID);
            var frame = pipe.exchange(Channel.NEXT, EMPTY);
            verify(frame.key().equals("id") && frame.topic().equals("raw")
                    && Arrays.equals(frame.value(), new byte[]{0, -61, -65})
                    && Arrays.equals(frame.mac(), new byte[]{109, 97, 99}));
            verify(!frame.toString().contains("raw"));
            verify(frame.traceparent().equals(PARENT) && frame.tracestate().equals("a=b"));
            verify(pipe.exchange(Channel.READ, EMPTY).status() == Channel.ABSENT);
            verify(pipe.exchange(Channel.RESOLVE, EMPTY).status() == Channel.UNAVAILABLE);
        }
        verify(!process.alive);
        try (Channel probe = new Pipe(new Child(reply(11, 0, EMPTY)), true, 5000)) {
            verify(probe.exchange(Channel.PROBE, new byte[1048576]).status() == Channel.OK);
        }
    }

    private static void trace(String parent, String state, boolean valid) throws IOException {
        var process = new Child(reply(12, 0, EMPTY));
        try (Channel pipe = new Pipe(process, false, 5000)) {
            pipe.parent(parent, state);
            byte[] expected = valid ? fields(parent, state) : fields("", "");
            var message = ByteBuffer.wrap(process.output.toByteArray());
            verify(message.getInt() == 0x4942010c && message.getInt() == expected.length);
            verify(message.slice().equals(ByteBuffer.wrap(expected)));
        }
    }

    private static void traces() throws IOException {
        trace(PARENT, "", true);
        trace(PARENT, "a=one,b=two", true);
        trace(PARENT, "a=" + "a".repeat(256) + ",b=" + "b".repeat(251), true);
        trace(null, null, false);
        trace(PARENT + "f", "", false);
        trace(PARENT.replace("0123456789abcdef", "0000000000000000"), "a=x", false);
        trace("", "a=x", false);
        trace(PARENT, "a=a\nb", false);
        trace(PARENT, "a=1,a=2", false);
        trace(PARENT, "a=é", false);
        trace(PARENT, "a=" + "a".repeat(256) + ",b=" + "b".repeat(252), false);
    }

    private static void completion() throws IOException {
        for (int op : new int[]{13, 14}) {
            var process = new Child(reply(op, 0, EMPTY));
            try (Channel pipe = new Pipe(process, false, 5000)) {
                pipe.finish(op == 13);
                var wire = ByteBuffer.wrap(process.output.toByteArray());
                verify(wire.getInt() == (0x49420100 | op) && wire.getInt() == 0 && !wire.hasRemaining());
            }
            verify(process.eof && !process.alive && !process.killed);
            reject(op, ONE, reply(op, 0, EMPTY));
            reject(op, EMPTY, reply(op, 0, ONE));
            reject(op, EMPTY, reply(op, 3, EMPTY));
            var failure = new Child(reply(op, 1, EMPTY));
            try (Channel pipe = new Pipe(failure, false, 5000)) {
                try {
                    pipe.finish(op == 13);
                    throw new AssertionError("unconfirmed trace completion");
                } catch (IOException expected) {
                    verify(!failure.alive);
                }
            }
        }
    }

    private static void shutdown() {
        var idle = new Child(EMPTY);
        new Pipe(idle, false, 5000).close();
        verify(idle.eof && !idle.killed && !idle.alive);
        var failed = new Child(EMPTY) {
            @Override public int exitValue() {
                super.exitValue();
                return 1;
            }
        };
        var exiting = new Pipe(failed, false, 5000);
        try {
            exiting.close();
            throw new AssertionError("Failure during drain was ignored");
        } catch (IllegalStateException expected) {
            verify(failed.eof && !failed.killed && !failed.alive);
        }
        exiting.close();
        var stalled = new Child(EMPTY) {
            @Override public boolean waitFor(long timeout, TimeUnit unit) {
                verify(timeout > 0 && unit.toSeconds(timeout) <= 10);
                return !alive;
            }
        };
        stalled.ignoreEof = true;
        var pipe = new Pipe(stalled, false, 5000);
        pipe.close();
        pipe.close();
        verify(stalled.eof && stalled.killed && !stalled.alive);
    }

    private static void writeTimeout() throws Exception {
        var started = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        var stuck = new Child(EMPTY) {
            @Override public OutputStream getOutputStream() {
                return new OutputStream() {
                    @Override public void write(int value) throws IOException {
                        started.countDown();
                        while (release.getCount() != 0) {
                            try {
                                if (!release.await(5, TimeUnit.SECONDS)) throw new AssertionError("write leaked");
                            } catch (InterruptedException ignored) {
                                // Real pipe writes can remain blocked until the peer exits.
                            }
                        }
                        throw new IOException("peer exited");
                    }
                    @Override public void close() { throw new AssertionError("flush raced write"); }
                };
            }
            @Override public void destroy() {
                super.destroy();
                release.countDown();
            }
        };
        try (var pipe = new Pipe(stuck, false, 500)) {
            pipe.exchange(Channel.OPEN, ONE);
            throw new AssertionError("missing write timeout");
        } catch (IOException expected) {
            verify(started.getCount() == 0 && stuck.killed && !stuck.alive);
        } finally {
            release.countDown();
        }
    }

    private static void environment() throws IOException {
        var allowed = Map.of(
                "INTAKE_BOOTSTRAP_PATH", "/e2e/connectors.yaml",
                "GALADRIL_INGESTION_GATEWAY_URL", "http://127.0.0.1:8081",
                "GALADRIL_INGESTION_KEY_FILE", "/run/ingestion-secrets/intake-key",
                "OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4317",
                "OTEL_EXPORTER_OTLP_PROTOCOL", "grpc",
                "DEPLOYMENT_ENVIRONMENT", "test",
                "HOSTNAME", "intake-candidate-2",
                "RUST_LOG", "off,intake_bindings=info,galadril_ingestion_bronze=warn",
                "AWS_EC2_METADATA_DISABLED", "true");
        var actual = new HashMap<>(allowed);
        actual.put("AWS_EC2_METADATA_DISABLED", "false");
        actual.put("INTAKE__CONNECTORS__KAFKA__BROKERS", "untrusted");
        actual.put("LD_PRELOAD", "/untrusted.so");
        actual.put("OTEL_EXPORTER_OTLP_HEADERS", "unsafe");
        actual.put("OTEL_RESOURCE_ATTRIBUTES", "untrusted=1");
        actual.put("RUST_LOG", "trace");
        Pipe.restrict(actual);
        verify(actual.equals(allowed));
        actual.put("INTAKE_BOOTSTRAP_PATH", "/connectors.yaml");
        Pipe.restrict(actual);
        actual.put("INTAKE_BOOTSTRAP_PATH", "/etc/galadril/connectors.yaml");
        actual.put("GALADRIL_INGESTION_GATEWAY_URL", "http://gateway:8081");
        actual.put("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector.observability.svc.cluster.local:4317");
        Pipe.restrict(actual);
        verify(actual.size() == allowed.size());
        for (String key : allowed.keySet()) {
            if (key.equals("AWS_EC2_METADATA_DISABLED") || key.equals("RUST_LOG")) continue;
            var bad = new HashMap<>(actual);
            bad.put(key, actual.get(key) + ".invalid");
            try {
                Pipe.restrict(bad);
                throw new AssertionError("invalid binding configuration accepted");
            } catch (IOException expected) {
                verify(!expected.getMessage().contains(".invalid"));
            }
        }
    }

    private static void timeout() throws Exception {
        var waiting = new CountDownLatch(1);
        var stopped = new CountDownLatch(1);
        var child = new Child(new InputStream() {
            @Override public int read() throws IOException {
                try {
                    waiting.await();
                    return -1;
                } catch (InterruptedException interrupted) {
                    stopped.countDown();
                    Thread.currentThread().interrupt();
                    throw new InterruptedIOException();
                }
            }
        });
        try (Channel pipe = new Pipe(child, false, 500)) {
            pipe.exchange(Channel.CONFIG, EMPTY);
            throw new AssertionError("missing timeout");
        } catch (IOException expected) {
            verify(!child.alive && stopped.await(1, TimeUnit.SECONDS));
        } finally {
            waiting.countDown();
        }
    }

    private static void concurrentShutdown(boolean interrupt) throws Exception {
        var started = new CountDownLatch(1);
        var released = new CountDownLatch(1);
        var process = new Child(new InputStream() {
            @Override public int read() throws IOException {
                started.countDown();
                try {
                    if (!released.await(5, TimeUnit.SECONDS)) throw new AssertionError("worker leaked");
                    return -1;
                } catch (InterruptedException stopped) {
                    Thread.currentThread().interrupt();
                    throw new InterruptedIOException();
                }
            }
        });
        var pipe = new Pipe(process, false, 5000);
        var result = new FutureTask<>(() -> {
            try {
                pipe.exchange(Channel.CONFIG, EMPTY);
                throw new AssertionError("cancelled reply accepted");
            } catch (IOException expected) {
                return Thread.currentThread().isInterrupted();
            }
        });
        var caller = Thread.ofPlatform().daemon().start(result);
        try {
            verify(started.await(2, TimeUnit.SECONDS));
            if (interrupt) {
                caller.interrupt();
            } else {
                try {
                    pipe.exchange(Channel.READ, EMPTY);
                    throw new AssertionError("concurrent request accepted");
                } catch (IOException expected) {
                    verify(process.output.size() == 8);
                }
            }
            verify(result.get(2, TimeUnit.SECONDS) == interrupt);
            verify(!process.alive);
        } finally {
            released.countDown();
            pipe.close();
            caller.join(2000);
        }
    }

    /** Runs the ABI checks with no native process or network access. */
    public static void main(String[] args) throws Exception {
        shutdown();
        completion();
        writeTimeout();
        malformed();
        roundTrip();
        traces();
        environment();
        timeout();
        concurrentShutdown(false);
        concurrentShutdown(true);
    }
}

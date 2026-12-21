package galadril.bindings;

import static galadril.bindings.Channel.*;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

/** Exercises the bounded operation vocabulary independently of the transport. */
public final class MeasuredChannelTest {
    private static final byte[] REQUEST = {1, 2, 3};
    private static final String[] OPERATIONS = {
            "binding", "notification", "inspect", "read", "reserve", "reject",
            "complete", "resolve", "prepare", "transfer"
    };

    private static final class Delegate implements Channel {
        final IOException offline = new IOException("private diagnostic");
        final RuntimeException aborted = new IllegalStateException("private runtime failure");
        final List<Integer> operations = new ArrayList<>();
        Reply reply;
        boolean closed;
        boolean parent;
        boolean finished;
        boolean failFast;
        boolean missing;

        @Override public Reply exchange(int opcode, byte[] payload) throws IOException {
            verify(payload == REQUEST);
            operations.add(opcode);
            if (failFast) throw aborted;
            if (missing) return null;
            if (reply == null) throw offline;
            return reply;
        }

        @Override public void parent(String traceparent, String tracestate) {
            parent = traceparent.equals("test-parent") && tracestate.equals("test-state");
        }

        @Override public void finish(boolean settled) { finished = settled; }

        @Override public void close() { closed = true; }
    }

    private static Reply reply(int status) {
        return new Reply(status, 1, "private", "pipeline", "revision", "source", "topic", "key",
                REQUEST, REQUEST, "brokers", "group", "notifications", "traceparent", "tracestate");
    }

    private static void verify(boolean condition) {
        if (!condition) throw new AssertionError("Unexpected binding measurement");
    }

    private static void observe(int opcode, int status, String expected) throws IOException {
        var delegate = new Delegate();
        delegate.reply = reply(status);
        List<String> measurements = new ArrayList<>();
        try (Channel channel = new MeasuredChannel(delegate, (operation, outcome, nanos) -> {
            verify(nanos >= 0);
            measurements.add(operation.label() + "/" + outcome.label());
        })) {
            verify(channel.exchange(opcode, REQUEST) == delegate.reply);
        }
        verify(delegate.closed && delegate.operations.equals(List.of(opcode)));
        verify(measurements.equals(expected.isEmpty() ? List.of() : List.of(expected)));
    }

    private static void operations() throws IOException {
        for (int opcode = 1; opcode <= OPERATIONS.length; opcode++) {
            String name = OPERATIONS[opcode - 1];
            observe(opcode, OK, name + "/success");
            observe(opcode, UNAVAILABLE, name + "/retry");
        }
        observe(INSPECT, ABSENT, "inspect/absent");
        observe(READ, ABSENT, "read/denied");
        observe(PUBLISH, ABSENT, "reserve/denied");
        observe(REJECTED, ABSENT, "reject/denied");
        observe(PUBLISHED, ABSENT, "complete/denied");
        observe(PREPARE, INVALID, "prepare/rejected");
        for (int opcode : new int[]{PARENT, SETTLED, FAILED, PROBE}) observe(opcode, OK, "");
    }

    private static void forwarding() throws IOException {
        var delegate = new Delegate();
        try (Channel channel = new MeasuredChannel(delegate, (operation, outcome, nanos) -> {
            throw new AssertionError("Trace controls must not be timed");
        })) {
            channel.parent("test-parent", "test-state");
            channel.finish(true);
            verify(delegate.parent && delegate.finished);
            channel.finish(false);
            verify(!delegate.finished && delegate.operations.isEmpty());
        }
        verify(delegate.closed);
    }

    private static void collectorOutage() throws IOException {
        var delegate = new Delegate();
        List<String> measurements = new ArrayList<>();
        try (Channel channel = new MeasuredChannel(delegate, (operation, outcome, nanos) -> {
            measurements.add(operation.label() + "/" + outcome.label());
            throw new IllegalStateException("observer unavailable");
        })) {
            delegate.reply = reply(OK);
            verify(channel.exchange(NEXT, REQUEST) == delegate.reply);
            delegate.reply = null;
            try {
                channel.exchange(READ, REQUEST);
                throw new AssertionError("Expected transport failure");
            } catch (IOException failure) {
                verify(failure == delegate.offline);
            }
            delegate.failFast = true;
            try {
                channel.exchange(PUBLISH, REQUEST);
                throw new AssertionError("Expected runtime failure");
            } catch (IllegalStateException failure) {
                verify(failure == delegate.aborted);
            }
            verify(!delegate.closed && delegate.operations.equals(List.of(NEXT, READ, PUBLISH)));
            verify(measurements.equals(List.of("transfer/success", "read/error", "reserve/error")));
            delegate.failFast = false;
            delegate.missing = true;
            verify(channel.exchange(INSPECT, REQUEST) == null);
            verify(measurements.getLast().equals("inspect/error"));
        }
    }

    /** Runs contract and observer failure checks without a collector or a native process. */
    public static void main(String[] args) throws IOException {
        operations();
        forwarding();
        collectorOutage();
    }
}

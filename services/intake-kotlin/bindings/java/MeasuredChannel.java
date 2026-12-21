package galadril.bindings;

import java.io.IOException;
import java.util.Objects;

/**
 * Measures synchronous calls on an exclusively owned binding. The session, reply
 * ownership and failures are unchanged. Only fixed labels and elapsed time leave it.
 */
public final class MeasuredChannel implements Channel {
    /** Private ABI operations with one stable metric name each. */
    public enum Operation {
        BINDING("binding"), NOTIFICATION("notification"), INSPECT("inspect"), READ("read"),
        PREPARE("prepare"), RESOLVE("resolve"), RESERVE("reserve"), REJECT("reject"),
        COMPLETE("complete"), TRANSFER("transfer");

        private final String label;

        Operation(String label) { this.label = label; }

        /** Returns the bounded operation attribute. */
        public String label() { return label; }
    }

    /** Result of one operation. Retry describes an unresolved attempt requiring replay. */
    public enum Outcome {
        SUCCESS("success"), RETRY("retry"), ABSENT("absent"), DENIED("denied"),
        REJECTED("rejected"), ERROR("error");

        private final String label;

        Outcome(String label) { this.label = label; }

        /** Returns the bounded outcome attribute. */
        public String label() { return label; }
    }

    /** Synchronous sink for completed calls. Implementations must not block or reenter the binding. */
    @FunctionalInterface
    public interface Observer {
        /** Records monotonic elapsed nanoseconds without access to the request or reply. */
        void record(Operation operation, Outcome outcome, long nanos);
    }

    private final Channel delegate;
    private final Observer observer;

    /** Transfers ownership of the delegate and borrows the observer until close. */
    public MeasuredChannel(Channel delegate, Observer observer) {
        this.delegate = Objects.requireNonNull(delegate);
        this.observer = Objects.requireNonNull(observer);
    }

    @Override public Reply exchange(int opcode, byte[] payload) throws IOException {
        Operation operation = operation(opcode);
        if (operation == null) return delegate.exchange(opcode, payload);

        Outcome outcome = Outcome.ERROR;
        long start = System.nanoTime();
        try {
            Reply reply = delegate.exchange(opcode, payload);
            if (reply != null) outcome = outcome(operation, reply.status());
            return reply;
        } finally {
            try {
                observer.record(operation, outcome, System.nanoTime() - start);
            } catch (RuntimeException ignored) {
                // A failed observation cannot change a permit result or obscure a transport failure.
            }
        }
    }

    private static Operation operation(int opcode) {
        return switch (opcode) {
            case CONFIG -> Operation.BINDING;
            case OPEN -> Operation.NOTIFICATION;
            case INSPECT -> Operation.INSPECT;
            case READ -> Operation.READ;
            case PUBLISH -> Operation.RESERVE;
            case REJECTED -> Operation.REJECT;
            case PUBLISHED -> Operation.COMPLETE;
            case RESOLVE -> Operation.RESOLVE;
            case PREPARE -> Operation.PREPARE;
            case NEXT -> Operation.TRANSFER;
            default -> null;
        };
    }

    private static Outcome outcome(Operation operation, int status) {
        return switch (status) {
            case OK -> Outcome.SUCCESS;
            case UNAVAILABLE -> Outcome.RETRY;
            case ABSENT -> operation == Operation.INSPECT ? Outcome.ABSENT : Outcome.DENIED;
            case INVALID -> Outcome.REJECTED;
            default -> Outcome.ERROR;
        };
    }

    @Override public void parent(String traceparent, String tracestate) throws IOException {
        delegate.parent(traceparent, tracestate);
    }

    @Override public void finish(boolean settled) throws IOException { delegate.finish(settled); }

    @Override public void close() { delegate.close(); }
}

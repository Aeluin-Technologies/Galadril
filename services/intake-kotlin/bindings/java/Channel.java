package galadril.bindings;

import java.io.Closeable;
import java.io.IOException;

/**
 * Exclusive, synchronous session with the private Rust binding. No method authenticates
 * the caller. The owning process must run from an immutable, operator-owned directory.
 */
public interface Channel extends Closeable {
    /** Connection coordinates, notification and object inspection. */
    int CONFIG = 1, OPEN = 2, INSPECT = 3;
    /** Gateway permit operations. */
    int READ = 4, PUBLISH = 5, REJECTED = 6, PUBLISHED = 7;
    /** Registry lookup, batch preparation and release of one signed record. */
    int RESOLVE = 8, PREPARE = 9, NEXT = 10;
    /** Separate isolated GOL projection check. */
    int PROBE = 11;
    /** Reset the optional W3C carrier before opening a notification. */
    int PARENT = 12;
    /** End the current trace. Neither operation commits offsets or changes permits. */
    int SETTLED = 13, FAILED = 14;
    /** Success, uncertain outcome, terminal absence and rejected batch. */
    int OK = 0, UNAVAILABLE = 1, ABSENT = 2, INVALID = 3;

    /**
     * Starts the fixed workload executable with its operator-provisioned environment.
     * @throws IOException if the executable cannot start
     */
    static Channel start() throws IOException {
        return Pipe.launch(false);
    }

    /**
     * Starts a projection-only child without inheriting deployment configuration.
     * @throws IOException if the executable cannot start
     */
    static Channel probe() throws IOException {
        return Pipe.launch(true);
    }

    /**
     * Borrows payload until return. Call from one blocking worker at a time.
     * A failed exchange invalidates this session and may have performed an effect.
     * @throws IOException on invalid framing, contention, cancellation or transport loss
     */
    Reply exchange(int opcode, byte[] payload) throws IOException;

    /**
     * Replaces the untrusted trace carrier, clearing it when missing or malformed.
     * A carrier never grants authority or supplies payload identity.
     * @throws IOException if the session cannot acknowledge the reset
     */
    default void parent(String traceparent, String tracestate) throws IOException {
        var request = TraceFields.accept(traceparent, tracestate).encode();
        trace(PARENT, request);
    }

    /**
     * Ends the current trace with the result observed by the Kafka adapter.
     * @throws IOException if the session cannot acknowledge trace completion
     */
    default void finish(boolean settled) throws IOException {
        trace(settled ? SETTLED : FAILED, new byte[0]);
    }

    private void trace(int operation, byte[] request) throws IOException {
        if (exchange(operation, request).status() != OK) {
            close();
            throw new IOException("Binding trace update failed");
        }
    }

    /**
     * Drains an idle child via EOF or aborts an in-flight call. Safe to repeat.
     * @throws IllegalStateException if the child fails during drain or termination cannot be confirmed
     */
    @Override void close();
}

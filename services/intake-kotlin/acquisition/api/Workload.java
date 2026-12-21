package galadril.acquisition;

/** One supervised reader and its control channel share a single deployment identity. */
public interface Workload extends Reader, Control, AutoCloseable {
    /** Invalidate pending reads and end the control session. */
    @Override void close();
}

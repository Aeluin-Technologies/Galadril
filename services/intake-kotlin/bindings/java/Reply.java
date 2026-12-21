package galadril.bindings;

/**
 * One decoded binding reply. Fields outside the operation are empty. The caller owns
 * the two byte arrays exclusively and must validate the domain projection before use.
 */
public record Reply(int status, int count, String tenant, String pipeline, String revision,
                    String source, String topic, String key, byte[] value, byte[] mac,
                    String brokers, String group, String notifications,
                    String traceparent, String tracestate) {
    /** Keep private coordinates and record data out of diagnostics. */
    @Override public String toString() { return "Reply[status=" + status + "]"; }
}

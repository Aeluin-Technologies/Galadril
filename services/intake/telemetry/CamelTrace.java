package galadril.telemetry;

import galadril.bindings.TraceFields;
import io.opentelemetry.context.Context;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.CancellationException;
import org.apache.camel.CamelContext;
import org.apache.camel.opentelemetry2.OpenTelemetryTracer;
import org.apache.camel.telemetry.Span;
import org.apache.camel.telemetry.SpanLifecycleManager;
import org.apache.camel.telemetry.propagation.CamelHeadersSpanContextPropagationExtractor;
import org.jetbrains.annotations.NotNull;

/**
 * One synchronous dispatch scope, owned by its calling thread through close.
 * Only W3C carriers cross the boundary. Tracing never observes exchanges or exceptions.
 */
public final class CamelTrace implements AutoCloseable {
    private static final String INGEST = "galadril.intake.observation.ingest";
    private static final String ACQUIRE = "galadril.intake.connector.acquire";
    private static final String PARENT = "traceparent";
    private static final String STATE = "tracestate";

    private TraceFields fields;
    private SpanLifecycleManager manager;
    private Span span;
    private boolean finished;

    /** Codes from the Galadril error registry. Only the code may reach the exporter. */
    public enum Failure {
        INVALID_INPUT("invalid_input"), INVALID_RESULT("invalid_result"),
        DEADLINE_EXCEEDED("deadline_exceeded"), UNAVAILABLE("unavailable"), INTERNAL("internal");

        private final String code;
        Failure(String code) { this.code = code; }
    }

    /** Receives one validated pair, including the empty pair that resets a previous carrier. */
    public interface Carrier {
        void parent(@NotNull String traceparent, @NotNull String tracestate);
    }

    /**
     * Starts one Camel span using the managed OpenTelemetry2 tracer. Disable automatic
     * endpoint tracing for this lane to prevent duplicate spans and Kafka key capture.
     * Disabled or unavailable tracing retains the validated upstream carrier.
     *
     * @throws CancellationException if instrumentation signals cancellation
     */
    public CamelTrace(CamelContext context, String parent, String state) {
        this(context, INGEST, parent, state);
    }

    /**
     * Starts one root span for a leased dispatch. No caller context, lease or source is trusted
     * as a propagation carrier. The caller must close the scope on its dispatch thread.
     *
     * @throws CancellationException if instrumentation signals cancellation
     */
    public static @NotNull CamelTrace acquisition(@NotNull CamelContext context) {
        return new CamelTrace(context, ACQUIRE, "", "");
    }

    private CamelTrace(CamelContext context, String name, String parent, String state) {
        fields = TraceFields.accept(parent, state);
        boolean ready = false;
        try {
            var tracer = context.hasService(OpenTelemetryTracer.class);
            if (tracer != null && tracer.getSpanLifecycleManager() != null) {
                try (var scope = Context.root().makeCurrent()) {
                    begin(tracer.getSpanLifecycleManager(), name);
                }
            }
            ready = true;
        } catch (CancellationException cancellation) {
            throw cancellation;
        } catch (RuntimeException unavailable) {
            // A telemetry failure must not change processing, admission or acknowledgment.
        } finally {
            if (!ready) close();
        }
    }

    private void begin(SpanLifecycleManager lifecycle, String name) {
        manager = lifecycle;
        var input = fields.parent().isEmpty()
                ? Map.<String, Object>of()
                : Map.<String, Object>of(PARENT, fields.parent(), STATE, fields.state());
        span = manager.create(name, "INTERNAL", null, new CamelHeadersSpanContextPropagationExtractor(input));
        if (ACQUIRE.equals(name)) return;
        // OpenTelemetry2 injects the explicit span. Activating it would additionally
        // put Camel's private baggage in the polling thread's ambient context.
        var output = new HashMap<String, String>();
        manager.inject(span, (key, value) -> {
            if (PARENT.equals(key) || STATE.equals(key)) output.put(key, value);
        }, false);
        var child = TraceFields.accept(output.get(PARENT), output.get(STATE));
        if (!child.parent().isEmpty() && (fields.parent().isEmpty()
                || fields.parent().regionMatches(3, child.parent(), 3, 32))) {
            fields = child;
        }
    }

    /** Transfers both fields together, before processing begins on the same thread. */
    public void propagate(Carrier receiver) {
        receiver.parent(fields.parent(), fields.state());
    }

    String parent() {
        return fields.parent();
    }

    String state() {
        return fields.state();
    }

    /** Ends a completed dispatch, including an empty poll, without error attributes. */
    public void complete() {
        finish(true, Failure.INTERNAL);
    }

    /**
     * Ends the span once. Report only outcome and never attach exception details.
     * The SDK context was restored at construction. Only the span remains open.
     */
    public void finish(boolean success, Failure failure) {
        if (finished) return;
        finished = true;
        if (span == null) return;
        try {
            if (!success) {
                attempt(() -> span.setTag("galadril.error.code", failure.code));
                attempt(() -> span.setError(true));
            }
        } finally {
            try {
                attempt(() -> manager.deactivate(span));
            } finally {
                attempt(() -> manager.close(span));
            }
        }
    }

    private static void attempt(Runnable cleanup) {
        try {
            cleanup.run();
        } catch (CancellationException cancellation) {
            throw cancellation;
        } catch (RuntimeException unavailable) {
            // Best-effort telemetry cleanup. Do not mask an in-flight processing failure.
        }
    }

    /** Records failure when the owner leaves the scope without an explicit outcome. */
    @Override public void close() {
        finish(false, Failure.INTERNAL);
    }
}

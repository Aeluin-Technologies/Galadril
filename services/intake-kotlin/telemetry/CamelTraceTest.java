package galadril.telemetry;

import io.opentelemetry.api.baggage.Baggage;
import io.opentelemetry.api.trace.SpanKind;
import io.opentelemetry.api.trace.StatusCode;
import io.opentelemetry.api.trace.propagation.W3CTraceContextPropagator;
import io.opentelemetry.context.Context;
import io.opentelemetry.context.propagation.ContextPropagators;
import io.opentelemetry.sdk.trace.ReadWriteSpan;
import io.opentelemetry.sdk.trace.ReadableSpan;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.SpanProcessor;
import io.opentelemetry.sdk.trace.data.SpanData;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CancellationException;
import org.apache.camel.impl.DefaultCamelContext;
import org.apache.camel.opentelemetry2.OpenTelemetryTracer;
import org.apache.camel.telemetry.Span;
import org.apache.camel.telemetry.SpanContextPropagationExtractor;
import org.apache.camel.telemetry.SpanContextPropagationInjector;
import org.apache.camel.telemetry.SpanLifecycleManager;

/** Exercises the managed Camel tracer against an in-memory SDK without network exporters. */
public final class CamelTraceTest {
    private static final String TRACE = "0123456789abcdef0123456789abcdef";
    private static final String UPSTREAM = "1234567890abcdef";
    private static final String PARENT = "00-" + TRACE + "-" + UPSTREAM + "-01";
    private static final String STATE = "vendor=sample";

    private static final class Capture implements SpanProcessor {
        final List<SpanData> finished = new ArrayList<>();

        @Override public boolean isStartRequired() { return false; }
        @Override public void onStart(Context parent, ReadWriteSpan span) {}
        @Override public boolean isEndRequired() { return true; }
        @Override public void onEnd(ReadableSpan span) { finished.add(span.toSpanData()); }
    }

    private static class Broken implements SpanLifecycleManager {
        private final SpanLifecycleManager original;
        private final Runnable fault;

        Broken(SpanLifecycleManager original, Runnable fault) {
            this.original = original;
            this.fault = fault;
        }

        @Override public Span create(String name, String kind, Span parent, SpanContextPropagationExtractor input) {
            return original.create(name, kind, parent, input);
        }

        @Override public void activate(Span span) { original.activate(span); }
        @Override public void deactivate(Span span) { original.deactivate(span); }
        @Override public void close(Span span) { original.close(span); }

        @Override public void inject(Span span, SpanContextPropagationInjector output, boolean extra) {
            original.inject(span, output, extra);
            fault.run();
        }
    }

    private static void verify(boolean condition) {
        if (!condition) throw new AssertionError("Camel trace contract");
    }

    private static void fallback(DefaultCamelContext context) {
        try (var trace = new CamelTrace(context, PARENT, STATE)) {
            verify(PARENT.equals(trace.parent()) && STATE.equals(trace.state()));
        }
    }

    private static void verifyExport(DefaultCamelContext context, Capture capture) {
        var before = Context.current();
        String child;
        try (var trace = new CamelTrace(context, PARENT, STATE)) {
            child = trace.parent();
            verify(STATE.equals(trace.state()));
            verify(Context.current() == before);
            verify(Baggage.current().getEntryValue("camelScope") == null);
            trace.finish(true, CamelTrace.Failure.UNAVAILABLE);
            trace.finish(false, CamelTrace.Failure.INTERNAL);
        }
        verify(Context.current() == before);
        verify(capture.finished.size() == 1);
        var span = capture.finished.getFirst();
        verify(span.getName().equals("galadril.intake.observation.ingest"));
        verify(span.getKind() == SpanKind.INTERNAL);
        verify(span.getParentSpanContext().isRemote() && span.getParentSpanId().equals(UPSTREAM));
        verify(child.equals("00-" + TRACE + "-" + span.getSpanId() + "-01"));
        verify(span.getTraceId().equals(TRACE) && span.getStatus().getStatusCode() != StatusCode.ERROR);
        verify(span.getAttributes().isEmpty() && span.getEvents().isEmpty());

        try (var trace = new CamelTrace(context, "invalid", "private=secret")) {
            verify(trace.state().isEmpty());
        }
        verify(capture.finished.size() == 2);
        var failed = capture.finished.getLast();
        verify(!failed.getParentSpanContext().isValid());
        verify(failed.getStatus().getStatusCode() == StatusCode.ERROR);
        verify("internal".equals(failed.getAttributes().get(
                io.opentelemetry.api.common.AttributeKey.stringKey("galadril.error.code"))));
        verify("true".equals(failed.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("error"))));
        verify(failed.getAttributes().size() == 2);
        verify(failed.getEvents().isEmpty() && failed.getStatus().getDescription().isEmpty());
        verify(Context.current() == before);
    }

    private static void verifyRecovery(DefaultCamelContext context, OpenTelemetryTracer tracer) {
        var before = Context.current();
        var original = tracer.getSpanLifecycleManager();
        tracer.setSpanLifecycleManager(new Broken(original, () -> { throw new IllegalStateException(); }));
        fallback(context);
        verify(Context.current() == before);
        tracer.setSpanLifecycleManager(new Broken(original, () -> { throw new CancellationException(); }));
        try {
            fallback(context);
            throw new AssertionError("Lost cancellation");
        } catch (CancellationException expected) {
            verify(Context.current() == before);
        }
        var error = new AssertionError("Test failure");
        tracer.setSpanLifecycleManager(new Broken(original, () -> { throw error; }));
        try {
            fallback(context);
            throw new AssertionError("Lost error");
        } catch (AssertionError expected) {
            verify(expected == error && Context.current() == before);
        }
        tracer.setSpanLifecycleManager(original);
    }

    private static void verifyBusinessFailure(DefaultCamelContext context, OpenTelemetryTracer tracer) {
        var before = Context.current();
        var original = tracer.getSpanLifecycleManager();
        var fault = new IllegalArgumentException("private");
        tracer.setSpanLifecycleManager(new Broken(original, () -> {}) {
            @Override public void deactivate(Span span) {
                super.deactivate(span);
                throw new IllegalStateException();
            }
        });
        try (var trace = new CamelTrace(context, PARENT, STATE)) {
            verify(!trace.parent().equals(PARENT));
            throw fault;
        } catch (IllegalArgumentException expected) {
            verify(expected == fault && Context.current() == before);
        }
        tracer.setSpanLifecycleManager(original);
    }

    /** Verifies fallback, remote parenting, error status, privacy and thread-local cleanup. */
    public static void main(String[] args) throws Exception {
        var capture = new Capture();
        try (var provider = SdkTracerProvider.builder().addSpanProcessor(capture).build();
             var context = new DefaultCamelContext()) {
            fallback(context);
            try (var trace = new CamelTrace(context, "invalid", STATE)) {
                verify(trace.parent().isEmpty() && trace.state().isEmpty());
            }
            context.getRegistry().bind("tracer", provider.get("intake-test"));
            context.getRegistry().bind("propagators", ContextPropagators.create(W3CTraceContextPropagator.getInstance()));
            var tracer = new OpenTelemetryTracer();
            tracer.setExcludePatterns("*");
            tracer.init(context);
            context.start();
            verify(context.hasService(OpenTelemetryTracer.class) == tracer);
            var ambient = Baggage.builder().put("private", "secret").build();
            try (var scope = ambient.makeCurrent()) {
                verifyExport(context, capture);
                verifyRecovery(context, tracer);
                verifyBusinessFailure(context, tracer);
            }
            System.out.println("Camel OTel parent, privacy, status, cancellation and cleanup verified");
        }
    }
}

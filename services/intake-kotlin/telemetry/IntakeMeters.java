package galadril.telemetry;

import galadril.bindings.MeasuredChannel;
import io.micrometer.core.instrument.DistributionSummary;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.TimeUnit;

/**
 * Bounded, process-local observations on the managed Quarkus registry. The API accepts
 * neither connector strings nor message metadata. Export is asynchronous and best effort.
 */
public final class IntakeMeters implements MeasuredChannel.Observer {
    private static final String PREFIX = "galadril.intake.";
    private static final String ENGINE = PREFIX + "engine";
    private static final String OUTCOME = PREFIX + "outcome";
    private static final String OPERATION = PREFIX + "operation";
    static final String DURATION = OPERATION + ".duration";
    static final String ROUTE = PREFIX + "route.duration";
    private static final double SECOND = TimeUnit.SECONDS.toNanos(1);

    private final MeterRegistry registry;
    private final String engine;

    /** Registers managed heap gauges once for the lifetime of the acquisition lane. */
    public IntakeMeters(MeterRegistry registry, boolean nativeImage) {
        this.registry = registry;
        engine = nativeImage ? "native" : "jvm";
        try {
            var runtime = Runtime.getRuntime();
            Gauge.builder(PREFIX + "heap.used", runtime, r -> r.totalMemory() - r.freeMemory())
                    .baseUnit("By").tag(ENGINE, engine).register(registry);
            Gauge.builder(PREFIX + "heap.committed", runtime, Runtime::totalMemory)
                    .baseUnit("By").tag(ENGINE, engine).register(registry);
        } catch (RuntimeException unavailable) {
            // A registry failure cannot withhold the consumer's first poll.
        }
    }

    /** Observes one completed binding round trip, including serialization and remote work. */
    @Override public void record(MeasuredChannel.Operation operation, MeasuredChannel.Outcome outcome, long nanos) {
        observe(DURATION, operation.label(), outcome.label(), nanos);
    }

    /** Measures dispatch through settlement decision, excluding the offset commit. */
    public void route(boolean settled, long start) {
        observe(ROUTE, null, outcome(settled), System.nanoTime() - start);
    }

    /** Measures only the synchronous Kafka producer call. */
    public void publish(boolean acknowledged, long start) {
        observe(DURATION, "publish", outcome(acknowledged), System.nanoTime() - start);
    }

    /** Measures only the manual offset commit, including uncertain returns. */
    public void commit(boolean committed, long start) {
        observe(DURATION, "commit", outcome(committed), System.nanoTime() - start);
    }

    private static String outcome(boolean success) {
        return success ? "success" : "retry";
    }

    private void observe(String name, String operation, String outcome, long nanos) {
        try {
            // The Quarkus bridge fixes Timer to milliseconds. Supply seconds explicitly
            // and let the existing OTel histogram supply count, sum and buckets.
            var summary = DistributionSummary.builder(name).baseUnit("s")
                    .tag(ENGINE, engine).tag(OUTCOME, outcome);
            if (operation != null) summary.tag(OPERATION, operation);
            summary.register(registry).record(nanos / SECOND);
        } catch (RuntimeException unavailable) {
            // No exporter failure can initiate a retry or mask an in-flight exception.
        }
    }
}

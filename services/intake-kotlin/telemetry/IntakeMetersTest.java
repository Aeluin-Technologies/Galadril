package galadril.telemetry;

import galadril.bindings.MeasuredChannel;
import io.micrometer.core.instrument.Meter;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.util.Set;
import java.util.stream.Collectors;

/** Qualifies each runtime label and seconds conversion without a second exporter. */
public final class IntakeMetersTest {
    private static void verify(boolean condition) {
        if (!condition) throw new AssertionError("Invalid Intake measurement");
    }

    private static void verifyEngine(boolean nativeImage) {
        var registry = new SimpleMeterRegistry();
        try {
            var signals = new IntakeMeters(registry, nativeImage);
            String engine = nativeImage ? "native" : "jvm";
            signals.record(MeasuredChannel.Operation.READ, MeasuredChannel.Outcome.DENIED, 12_500_000L);
            signals.record(MeasuredChannel.Operation.READ, MeasuredChannel.Outcome.DENIED, 25_000_000L);
            var permits = registry.get("galadril.intake.operation.duration")
                    .tag("galadril.intake.operation", "read")
                    .tag("galadril.intake.outcome", "denied").summary();
            verify(permits.count() == 2 && Math.abs(permits.totalAmount() - 0.0375) < 1E-9);
            verify("s".equals(permits.getId().getBaseUnit()));

            signals.route(false, System.nanoTime() - 10_000_000L);
            signals.commit(true, System.nanoTime());
            signals.publish(false, System.nanoTime());
            verify(registry.get("galadril.intake.route.duration").tag("galadril.intake.outcome", "retry")
                    .summary().totalAmount() >= 0.01);
            verify(registry.getMeters().size() == 6);
            for (Meter meter : registry.getMeters()) {
                var id = meter.getId();
                verify(engine.equals(id.getTag("galadril.intake.engine")));
                var keys = id.getTags().stream().map(tag -> tag.getKey()).collect(Collectors.toSet());
                if (id.getType() == Meter.Type.GAUGE) {
                    verify(keys.equals(Set.of("galadril.intake.engine")));
                    verify(registry.get(id.getName()).gauge().value() > 0);
                    verify("By".equals(id.getBaseUnit()));
                } else {
                    verify(keys.equals(id.getName().endsWith("route.duration")
                            ? Set.of("galadril.intake.engine", "galadril.intake.outcome")
                            : Set.of("galadril.intake.engine", "galadril.intake.operation", "galadril.intake.outcome")));
                }
            }
        } finally {
            registry.close();
        }
    }

    public static void main(String[] args) {
        verifyEngine(false);
        verifyEngine(true);
        var outage = new SimpleMeterRegistry();
        try {
            outage.config().onMeterAdded(meter -> { throw new IllegalStateException(); });
            var signals = new IntakeMeters(outage, false);
            signals.commit(true, System.nanoTime());
            signals.route(false, System.nanoTime());
            signals.publish(true, System.nanoTime());
        } finally {
            outage.close();
        }
    }
}

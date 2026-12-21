package galadril.telemetry;

import io.micrometer.core.instrument.Meter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.opentelemetry.instrumentation.micrometer.v1_5.OpenTelemetryMeterRegistry;
import io.opentelemetry.sdk.autoconfigure.AutoConfiguredOpenTelemetrySdk;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.metrics.InstrumentType;
import io.opentelemetry.sdk.metrics.data.AggregationTemporality;
import io.opentelemetry.sdk.metrics.data.MetricData;
import io.opentelemetry.sdk.metrics.export.CollectionRegistration;
import io.opentelemetry.sdk.metrics.export.MetricReader;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;

/** Exercises both engine labels, complete cardinality bounds and registry failures. */
public final class ConnectorMetersTest {
    private static final String PREFIX = "galadril.intake.";
    private static final String ROUTES = PREFIX + "connector.routes";
    private static final String EVENTS = PREFIX + "connector.events";
    private static final String DURATION = PREFIX + "connector.duration";
    private static final String ENGINE = PREFIX + "engine";
    private static final String FAMILY = PREFIX + "family";
    private static final String STATE = PREFIX + "state";
    private static final String OUTCOME = PREFIX + "outcome";
    private static final String EVENT = PREFIX + "event";
    private static final List<String> FAMILIES = List.of(
            "infrastructure", "industrial", "edge", "earth", "transport", "finance", "plugin");
    private static final List<String> EVENTS_ALLOWED = List.of(
            "reconnect", "saturated", "admitted", "denied", "delivered", "rejected", "failed", "probe");
    private static final List<String> OUTCOMES = List.of("success", "denied", "rejected", "absent", "retry", "error");

    private static void verify(boolean condition) {
        if (!condition) throw new AssertionError("Unexpected acquisition telemetry");
    }

    private static void snapshot(MeterRegistry registry, int active, int failed, int suspended, int pending) {
        verify(registry.get(ROUTES).tag(STATE, "active").gauge().value() == active);
        verify(registry.get(ROUTES).tag(STATE, "failed").gauge().value() == failed);
        verify(registry.get(ROUTES).tag(STATE, "suspended").gauge().value() == suspended);
        verify(registry.get(ROUTES).tag(STATE, "pending").gauge().value() == pending);
    }

    private static void invalid(ConnectorMeters signals, MeterRegistry registry) {
        snapshot(registry, 0, 0, 0, 0);
        signals.routes(1, 2, 3, 4);
        snapshot(registry, 1, 2, 3, 4);
        signals.routes(-1, 0, 0, 0);
        signals.routes(0, -1, 0, 0);
        signals.routes(0, 0, -1, 0);
        signals.routes(0, 0, 0, -1);
        snapshot(registry, 1, 2, 3, 4);
        signals.routes(0, 0, 0, 0);
        snapshot(registry, 0, 0, 0, 0);
        for (String invalid : new String[]{null, "", "EDGE", "edge ", "tenant/secret", "https://private.invalid"}) {
            signals.event(invalid, "delivered");
            signals.event("earth", invalid);
            signals.duration(invalid, "success", 1);
            signals.duration("transport", invalid, 1);
        }
        signals.duration("finance", "success", -1);
        verify(registry.getMeters().size() == 4);
    }

    private static void inventory(MeterRegistry registry, String engine) {
        verify(registry.getMeters().size() == 4 + FAMILIES.size() * (EVENTS_ALLOWED.size() + OUTCOMES.size()));
        for (Meter meter : registry.getMeters()) {
            var id = meter.getId();
            verify(engine.equals(id.getTag(ENGINE)));
            var keys = id.getTags().stream().map(tag -> tag.getKey()).collect(Collectors.toSet());
            switch (id.getName()) {
                case ROUTES -> {
                    verify(keys.equals(Set.of(ENGINE, STATE)));
                    verify("{route}".equals(id.getBaseUnit()));
                }
                case EVENTS -> {
                    verify(keys.equals(Set.of(ENGINE, FAMILY, EVENT)));
                    verify("{event}".equals(id.getBaseUnit()));
                }
                case DURATION -> {
                    verify(keys.equals(Set.of(ENGINE, FAMILY, OUTCOME)));
                    verify("s".equals(id.getBaseUnit()));
                }
                default -> throw new AssertionError("Unexpected metric");
            }
        }
    }

    private static void verifyEngine(boolean nativeImage) {
        var registry = new SimpleMeterRegistry();
        try {
            var signals = new ConnectorMeters(registry, nativeImage);
            invalid(signals, registry);
            for (String family : FAMILIES) {
                for (String event : EVENTS_ALLOWED) {
                    signals.event(family, event);
                    signals.event(family, event);
                    verify(registry.get(EVENTS).tag(FAMILY, family).tag(EVENT, event).counter().count() == 2);
                }
                for (String outcome : OUTCOMES) {
                    signals.duration(family, outcome, 0);
                    signals.duration(family, outcome, 1_250_000_000L);
                    var summary = registry.get(DURATION).tag(FAMILY, family).tag(OUTCOME, outcome).summary();
                    verify(summary.count() == 2 && summary.totalAmount() == 1.25);
                }
            }
            inventory(registry, nativeImage ? "native" : "jvm");
        } finally {
            registry.close();
        }
    }

    private static final class Capture implements MetricReader {
        private CollectionRegistration registration;

        @Override public void register(CollectionRegistration hooks) { registration = hooks; }
        @Override public CompletableResultCode forceFlush() { return CompletableResultCode.ofSuccess(); }
        @Override public CompletableResultCode shutdown() { return CompletableResultCode.ofSuccess(); }
        @Override public AggregationTemporality getAggregationTemporality(InstrumentType type) {
            return AggregationTemporality.CUMULATIVE;
        }
    }

    private static void bridge() {
        var capture = new Capture();
        var builder = AutoConfiguredOpenTelemetrySdk.builder().disableShutdownHook();
        new IntakeTelemetry().customize(builder);
        builder.addMeterProviderCustomizer((provider, config) -> provider.registerMetricReader(capture));
        try (var sdk = builder.build().getOpenTelemetrySdk()) {
            var registry = OpenTelemetryMeterRegistry.create(sdk);
            try {
                var signals = new ConnectorMeters(registry, true);
                signals.routes(1, 2, 3, 4);
                signals.event("earth", "admitted");
                signals.duration("earth", "success", 250_000_000L);
                var exported = capture.registration.collectAllMetrics().stream()
                        .collect(Collectors.toMap(MetricData::getName, data -> data));
                verify(exported.keySet().equals(Set.of(ROUTES, EVENTS, DURATION)));
                verify(exported.get(ROUTES).getDoubleGaugeData().getPoints().size() == 4);
                verify(exported.get(EVENTS).getDoubleSumData().isMonotonic());
                verify("{route}".equals(exported.get(ROUTES).getUnit()));
                verify("{event}".equals(exported.get(EVENTS).getUnit()));
                verify("s".equals(exported.get(DURATION).getUnit()));
                var points = exported.get(DURATION).getHistogramData().getPoints();
                verify(points.size() == 1);
                var point = points.iterator().next();
                verify(point.getCount() == 1 && point.getSum() == 0.25);
                verify(point.getBoundaries().size() == 20 && point.getBoundaries().contains(0.00001));
            } finally {
                registry.close();
            }
        }
    }

    /** Runs the complete label corpus without a network exporter. */
    public static void main(String[] args) {
        verifyEngine(false);
        verifyEngine(true);
        bridge();
        var outage = new SimpleMeterRegistry();
        try {
            outage.config().onMeterAdded(meter -> { throw new IllegalStateException(); });
            var signals = new ConnectorMeters(outage, false);
            signals.routes(0, 0, 0, 1);
            signals.event("industrial", "saturated");
            signals.duration("industrial", "retry", 50L);
        } finally {
            outage.close();
        }
    }
}

package galadril.telemetry;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.DistributionSummary;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.function.ToIntFunction;

/**
 * Worker-local instruments on the managed Quarkus registry. Only exact Weaver labels reach the
 * bridge. No connector identity, address, diagnostic or configuration is retained.
 */
public final class ConnectorMeters {
    private static final String PREFIX = "galadril.intake.";
    private static final String ENGINE = PREFIX + "engine";
    private static final String FAMILY = PREFIX + "family";
    static final String DURATION = PREFIX + "connector.duration";
    private static final Set<String> FAMILIES = Set.of(
            "infrastructure", "industrial", "edge", "earth", "transport", "finance", "plugin");
    private static final Set<String> EVENTS = Set.of(
            "reconnect", "saturated", "admitted", "denied", "delivered", "rejected", "failed", "probe");
    private static final Set<String> OUTCOMES = Set.of("success", "denied", "rejected", "absent", "retry", "error");
    private static final double SECOND = TimeUnit.SECONDS.toNanos(1);

    private record Snapshot(int active, int failed, int suspended, int pending) {}

    private final MeterRegistry registry;
    private final String engine;
    private volatile Snapshot snapshot = new Snapshot(0, 0, 0, 0);

    /** Construct once per worker lifetime. Quarkus owns registry export and shutdown. */
    public ConnectorMeters(MeterRegistry registry, boolean nativeImage) {
        this.registry = registry;
        engine = nativeImage ? "native" : "jvm";
        gauge("active", Snapshot::active);
        gauge("failed", Snapshot::failed);
        gauge("suspended", Snapshot::suspended);
        gauge("pending", Snapshot::pending);
    }

    private void gauge(String state, ToIntFunction<Snapshot> count) {
        try {
            Gauge.builder(PREFIX + "connector.routes", () -> count.applyAsInt(snapshot))
                    .baseUnit("{route}").tag(ENGINE, engine).tag(PREFIX + "state", state)
                    .register(registry);
        } catch (RuntimeException unavailable) {
            // A failed gauge cannot prevent worker startup or registration of the other states.
        }
    }

    /** Publish the latest reconciliation counts together. Discard incomplete negative snapshots. */
    public void routes(int active, int failed, int suspended, int pending) {
        if (active >= 0 && failed >= 0 && suspended >= 0 && pending >= 0) {
            snapshot = new Snapshot(active, failed, suspended, pending);
        }
    }

    /** Count one lifecycle event. Unknown families and events produce no series. */
    public void event(String family, String event) {
        if (family == null || event == null || !FAMILIES.contains(family) || !EVENTS.contains(event)) return;
        try {
            Counter.builder(PREFIX + "connector.events").baseUnit("{event}")
                    .tag(ENGINE, engine).tag(FAMILY, family).tag(PREFIX + "event", event)
                    .register(registry).increment();
        } catch (RuntimeException unavailable) {
            // A failed counter cannot change an acquisition decision.
        }
    }

    /** Record one completed acquisition in seconds. Its histogram count is the attempt count. */
    public void duration(String family, String outcome, long elapsedNanos) {
        if (elapsedNanos < 0 || family == null || outcome == null
                || !FAMILIES.contains(family) || !OUTCOMES.contains(outcome)) return;
        try {
            DistributionSummary.builder(DURATION).baseUnit("s")
                    .tag(ENGINE, engine).tag(FAMILY, family).tag(PREFIX + "outcome", outcome)
                    .register(registry).record(elapsedNanos / SECOND);
        } catch (RuntimeException unavailable) {
            // Export failures cannot initiate retries or obscure the original acquisition error.
        }
    }
}

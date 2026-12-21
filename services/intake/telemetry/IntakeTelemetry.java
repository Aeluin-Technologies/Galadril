package galadril.telemetry;

import galadril.bindings.Deployment;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.sdk.autoconfigure.AutoConfiguredOpenTelemetrySdkBuilder;
import io.opentelemetry.sdk.metrics.Aggregation;
import io.opentelemetry.sdk.metrics.InstrumentSelector;
import io.opentelemetry.sdk.metrics.InstrumentType;
import io.opentelemetry.sdk.metrics.View;
import io.opentelemetry.sdk.resources.Resource;
import io.quarkus.opentelemetry.runtime.AutoConfiguredOpenTelemetrySdkBuilderCustomizer;
import jakarta.annotation.Priority;
import jakarta.inject.Singleton;
import java.io.IOException;
import java.util.List;

/**
 * Finalizes the existing SDK's views after Quarkus defaults. No additional reader,
 * registry, endpoint or exporter is created.
 */
@Singleton
@Priority(-1)
public final class IntakeTelemetry implements AutoConfiguredOpenTelemetrySdkBuilderCustomizer {
    private static final List<Double> SECONDS = List.of(
            0.00001, 0.00005, 0.0001, 0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.25,
            0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0, 600.0, 3000.0);

    /** Keeps one histogram per duration and discards the bridge's additional rolling maximum. */
    @Override public void customize(AutoConfiguredOpenTelemetrySdkBuilder builder) {
        builder.addResourceCustomizer((previous, config) -> identity());
        builder.addMeterProviderCustomizer((provider, config) -> {
            // Batch processors create generic queueSize and processedSpans
            // instruments independently of the Micrometer binder settings.
            var drop = View.builder().setAggregation(Aggregation.drop()).build();
            for (String scope : List.of("io.opentelemetry.sdk.trace", "io.opentelemetry.sdk.logs")) {
                provider.registerView(InstrumentSelector.builder().setMeterName(scope).build(), drop);
            }
            for (String name : List.of(IntakeMeters.DURATION, IntakeMeters.ROUTE, ConnectorMeters.DURATION)) {
                provider.registerView(InstrumentSelector.builder().setName(name)
                                .setType(InstrumentType.HISTOGRAM).build(),
                        View.builder().setAggregation(Aggregation.explicitBucketHistogram(SECONDS)).build());
                provider.registerView(InstrumentSelector.builder().setName(name + ".max")
                                .setType(InstrumentType.OBSERVABLE_GAUGE).build(), drop);
            }
            return provider;
        });
    }

    private static Resource identity() {
        try {
            var deployment = Deployment.accept(System.getenv());
            var attributes = Attributes.builder()
                    .put("service.name", "galadril-intake")
                    .put("service.version", "0.1.0")
                    .put("service.instance.id", deployment.instance())
                    .put("deployment.environment.name", deployment.environment())
                    .build();
            return Resource.getDefault().merge(Resource.create(attributes));
        } catch (IOException invalid) {
            throw new IllegalStateException("Invalid workload identity", invalid);
        }
    }
}

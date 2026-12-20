package galadril.intake.composition

import galadril.intake.adapter.registerPreview
import galadril.intake.application.PreviewBatches
import jakarta.enterprise.context.ApplicationScoped
import org.apache.camel.builder.RouteBuilder

/**
 * Camel Quarkus entry point for the synthetic preview.
 *
 * Invariant: The route always uses the local preview use case.
 * Errors: Startup failures propagate to the container.
 * Safety: CDI owns the route and no external clients are created.
 *
 * @constructor Wires the stateless use case into the direct consumer.
 */
@ApplicationScoped
public open class PreviewRoute : RouteBuilder() {
    /**
     * Wires the internal handler at startup.
     *
     * Invariant: The application owns the use case.
     * Errors: A registration failure prevents startup.
     * Safety: No route definition is supplied by the caller.
     */
    public override fun configure() {
        registerPreview(PreviewBatches())
    }
}

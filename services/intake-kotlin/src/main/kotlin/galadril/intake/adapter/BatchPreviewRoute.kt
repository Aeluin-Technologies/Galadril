package galadril.intake.adapter

import galadril.intake.application.PreviewBatches
import org.apache.camel.Exchange
import org.apache.camel.Message
import org.apache.camel.Processor
import org.apache.camel.builder.RouteBuilder

/**
 * Registers the synchronous preview consumer on the supplied builder.
 *
 * Invariant: One fixed direct endpoint accepts only an integer body.
 * Errors: Invalid bodies yield a typed rejection and configuration errors propagate.
 * Safety: The processor retains no exchange and uses no caller headers.
 *
 * @param preview The stateless use case supplied by the composition root.
 */
public fun RouteBuilder.registerPreview(preview: PreviewBatches) {
    from("direct:intake-preview")
        .routeId("intake-preview")
        .process(PreviewProcessor(preview))
}

private class PreviewProcessor(
    private val preview: PreviewBatches,
) : Processor {
    /**
     * Replaces the request body with the application result.
     *
     * Invariant: The processor accepts integers without coercion.
     * Errors: A missing message fails the exchange. A missing body yields a typed rejection.
     * Safety: No exchange data escapes this invocation.
     */
    override fun process(exchange: Exchange) {
        val message: Message? = exchange.message
        if (message == null) {
            exchange.setException(IllegalStateException("Missing Camel message"))
            return
        }
        val rows =
            when (val body = message.body) {
                is Int -> body
                else -> null
            }
        message.body = preview.plan(rows)
    }
}

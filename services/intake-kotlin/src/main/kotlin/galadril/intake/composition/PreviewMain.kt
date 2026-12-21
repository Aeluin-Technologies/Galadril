package galadril.intake.composition

import galadril.intake.application.Preview
import io.quarkus.runtime.QuarkusApplication
import io.quarkus.runtime.annotations.QuarkusMain
import jakarta.inject.Inject
import org.apache.camel.ProducerTemplate
import org.apache.camel.quarkus.core.CamelRuntime
import java.util.logging.Logger

private const val SAMPLE_ROWS = 33
private const val EXPECTED_BATCHES = 2

/**
 * Runs one synthetic preview through the Quarkus-managed Camel context.
 *
 * Invariant: The request body and direct endpoint are fixed at build time.
 * Errors: Unexpected Camel failures propagate to the Quarkus command runner.
 * Safety: The command starts and stops the runtime, including on failure.
 *
 * @constructor Receives the Camel Quarkus runtime from CDI.
 */
@QuarkusMain
public class PreviewMain
    @Inject
    constructor(
        private val runtime: CamelRuntime,
    ) : QuarkusApplication {
        /**
         * Runs the preview once and logs a constant success message.
         *
         * Invariant: Command arguments never affect the route or payload.
         * Errors: A missing producer or incorrect result returns one. Success returns zero.
         * Safety: The producer closes before the command exits, including on failure.
         */
        public override fun run(vararg args: String): Int =
            try {
                runtime.start()
                preview()
            } finally {
                runtime.stop()
            }

        private fun preview(): Int {
            val producer: ProducerTemplate = runtime.camelContext.createProducerTemplate() ?: return 1
            val result: Preview? =
                producer.use {
                    it.requestBody("direct:intake-preview?block=false", SAMPLE_ROWS, Preview::class.java)
                }
            return if (result is Preview.Planned && result.batches == EXPECTED_BATCHES) {
                Logger.getLogger(PreviewMain::class.java.name).info("Intake preview passed")
                0
            } else {
                1
            }
        }
    }

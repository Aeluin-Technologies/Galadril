package galadril.intake.composition

import galadril.bindings.Channel
import galadril.bindings.MeasuredChannel
import galadril.intake.adapter.KafkaLane
import galadril.intake.adapter.NativeAcquisition
import galadril.intake.adapter.verifyProjection
import galadril.telemetry.IntakeMeters
import io.micrometer.core.instrument.MeterRegistry
import io.quarkus.runtime.ImageMode
import io.quarkus.runtime.Quarkus
import io.quarkus.runtime.QuarkusApplication
import io.quarkus.runtime.annotations.QuarkusMain
import jakarta.inject.Inject
import org.apache.camel.CamelContext
import org.apache.camel.quarkus.core.CamelRuntime
import java.io.IOException

private object Shutdown : Runnable {
    /**
     * Signals the Quarkus owner that the lane is fenced.
     *
     * Invariant: A failed notification requests a nonzero exit.
     * Errors: Runtime failures propagate to the caller.
     * Safety: The polling thread cannot wait for its own shutdown.
     */
    override fun run() {
        Quarkus.asyncExit(1)
    }
}

/**
 * Runs a single supervised Bronze consumer or an isolated qualification command.
 *
 * Invariant: The service starts only with no arguments and a validated binding.
 * Errors: Failed startup or uncertain settlement terminates the workload for replay.
 * Safety: The calling thread owns the runtime and joins the polling lane before teardown.
 *
 * @constructor Receives the Quarkus managed Camel runtime and bridged registry.
 */
@QuarkusMain
public class IntakeMain
    @Inject
    constructor(
        private val runtime: CamelRuntime,
        registry: MeterRegistry,
    ) : QuarkusApplication {
        private val meters = IntakeMeters(registry, ImageMode.current().isNativeImage)

        /**
         * Selects only the two fixed checks or the operator-provisioned service.
         *
         * Invariant: Arguments never reach Camel or determine network addresses.
         * Errors: Unknown arguments and channel failures yield a nonzero exit status.
         * Safety: Qualification commands run without opening production connectors.
         */
        public override fun run(vararg args: String): Int =
            try {
                when (args.toList()) {
                    emptyList<String>() -> consume(Channel.start())
                    listOf("--preview") -> PreviewMain(runtime).run()
                    listOf("--verify-gol") -> probe(Channel.probe())
                    else -> 1
                }
            } catch (_: IOException) {
                1
            }

        /**
         * Qualifies an isolated projection session.
         *
         * Invariant: A missing session can never constitute a successful check.
         * Errors: Unexpected projections return one and transport failures propagate.
         * Safety: Takes ownership of the supplied channel and always closes it.
         */
        public fun probe(channel: Channel?): Int {
            if (channel == null) return 1
            return try {
                verifyProjection(channel)
            } finally {
                channel.close()
            }
        }

        /**
         * Takes exclusive ownership of an acquisition channel for the service lifetime.
         *
         * Invariant: No notification may be processed before the connector handshake.
         * Errors: Missing components prevent startup. Unhandled failures propagate after cleanup.
         * Safety: Closing the channel discards all unacknowledged, transient state.
         */
        public fun consume(channel: Channel?): Int {
            if (channel == null) return 1
            return try {
                val acquisition = NativeAcquisition.connect(MeasuredChannel(channel, meters))
                if (acquisition == null) 1 else supervise(acquisition)
            } finally {
                channel.close()
            }
        }

        private fun supervise(acquisition: NativeAcquisition): Int =
            try {
                runtime.start()
                val context: CamelContext? = runtime.camelContext
                if (context == null) 1 else poll(context, acquisition)
            } finally {
                runtime.stop()
            }

        private fun poll(
            context: CamelContext,
            acquisition: NativeAcquisition,
        ): Int {
            val lane = KafkaLane.open(context, acquisition, acquisition.subscription, meters, Shutdown) ?: return 1
            return try {
                lane.start()
                runtime.waitForExit()
            } finally {
                lane.close()
            }
        }
    }

package galadril.intake.composition

import galadril.acquisition.Inventory
import galadril.acquisition.Routes
import galadril.acquisition.Worker
import galadril.acquisition.Workload
import galadril.bindings.Channel
import galadril.bindings.MeasuredChannel
import galadril.intake.adapter.AcquisitionAdapter
import galadril.intake.adapter.KafkaLane
import galadril.intake.adapter.NativeAcquisition
import galadril.intake.adapter.verifyProjection
import galadril.intake.application.Reconcile
import galadril.telemetry.ConnectorMeters
import galadril.telemetry.IntakeMeters
import io.micrometer.core.instrument.MeterRegistry
import io.quarkus.runtime.ApplicationLifecycleManager
import io.quarkus.runtime.ImageMode
import io.quarkus.runtime.Quarkus
import io.quarkus.runtime.QuarkusApplication
import io.quarkus.runtime.annotations.QuarkusMain
import jakarta.inject.Inject
import org.apache.camel.CamelContext
import org.apache.camel.quarkus.core.CamelRuntime
import java.io.IOException
import java.util.concurrent.TimeUnit
import java.util.function.BooleanSupplier
import java.util.function.LongConsumer

private class WorkerClock(
    private val context: CamelContext,
) : BooleanSupplier,
    LongConsumer {
    /**
     * Permit another worker iteration until the host begins shutdown.
     *
     * Invariant: Both the VM and Camel are running before a new lease.
     * Errors: A stopped context terminates the polling loop.
     * Safety: No new consumer outlives the managed application context.
     */
    override fun getAsBoolean(): Boolean = context.isStarted && !ApplicationLifecycleManager.isVmShuttingDown()

    /**
     * Pace the application thread between acquisitions.
     *
     * Invariant: The delay is a bounded policy value in milliseconds.
     * Errors: Interruption propagates through the owner for teardown.
     * Safety: The application calls this outside any event loop.
     */
    override fun accept(value: Long) {
        TimeUnit.MILLISECONDS.sleep(value)
    }
}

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
 * Runs a Bronze consumer, an isolated acquisition worker or a qualification command.
 *
 * Invariant: A worker never opens the Bronze binding or its publication keys.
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
        private val registry: MeterRegistry,
    ) : QuarkusApplication {
        private val meters = IntakeMeters(registry, ImageMode.current().isNativeImage)

        /**
         * Selects the fixed checks and the operator-provisioned service roles.
         *
         * Invariant: Arguments never reach Camel or determine network addresses.
         * Errors: Unknown arguments and channel failures yield a nonzero exit status.
         * Safety: Qualification commands run without opening production connectors.
         */
        public override fun run(vararg args: String): Int =
            try {
                when (args.toList()) {
                    emptyList<String>() -> consume(Channel.start())
                    listOf("--acquire") -> acquire(Worker.open())
                    listOf("--preview") -> PreviewMain(runtime).run()
                    listOf("--verify-catalog") -> inventory()
                    listOf("--verify-gol") -> probe(Channel.probe())
                    else -> 1
                }
            } catch (_: IOException) {
                1
            }

        private fun inventory(): Int =
            try {
                runtime.start()
                Inventory.verify(runtime.camelContext, ImageMode.current().isNativeImage)
            } finally {
                runtime.stop()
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

        /**
         * Run one operator-provisioned acquisition session on a private Camel context.
         *
         * Invariant: The worker reads only under fresh control-plane leases.
         * Errors: Missing runtime context or failed teardown prevents further acquisition.
         * Safety: Takes ownership of the session until all routes have stopped.
         */
        public fun acquire(worker: Workload?): Int {
            if (worker == null) return 1
            return try {
                supervise(worker)
            } finally {
                worker.close()
            }
        }

        private fun supervise(worker: Workload): Int =
            try {
                runtime.start()
                val context: CamelContext? = runtime.camelContext
                runWorker(context, worker)
            } finally {
                runtime.stop()
            }

        private fun runWorker(
            context: CamelContext?,
            worker: Workload,
        ): Int =
            if (context == null) {
                1
            } else {
                val routes = Routes(context, worker)
                try {
                    val metrics = ConnectorMeters(registry, ImageMode.current().isNativeImage)
                    val port = AcquisitionAdapter(worker, routes, metrics)
                    val clock = WorkerClock(context)
                    AcquisitionLoop(Reconcile(port)).run(clock, clock)
                } finally {
                    routes.close()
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

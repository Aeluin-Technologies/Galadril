package galadril.intake.composition

import galadril.intake.application.Cycle
import galadril.intake.application.Reconcile
import java.util.function.BooleanSupplier
import java.util.function.LongConsumer

private const val ACTIVE_MS = 100L
private const val IDLE_MS = 1000L
private const val RETRY_MS = 2000L

/**
 * Supervises one worker on the application thread without background consumers.
 *
 * Invariant: A poll and its settlement complete before the next request.
 * Errors: An unconfirmed teardown fences the worker. Cancellation propagates to the host.
 * Safety: The enclosing owner must close routes even when a poll or sleep throws.
 *
 * @constructor Borrows the reconciliation service for one running Camel context.
 */
public class AcquisitionLoop(
    private val service: Reconcile,
) {
    /**
     * Poll until the host requests shutdown, with bounded pacing after every attempt.
     *
     * Invariant: Failures never trigger an immediate retry or reuse of a lease.
     * Errors: Returns one on a terminal failure or incomplete route removal.
     * Safety: The host owns the worker and guarantees final cleanup on interruption.
     */
    public fun run(
        running: BooleanSupplier,
        pause: LongConsumer,
    ): Int {
        while (running.asBoolean) {
            val result = service.poll()
            if (result == Cycle.FAILED) return 1
            pause.accept(
                when {
                    result == Cycle.ACQUIRED -> ACTIVE_MS
                    result == Cycle.IDLE -> IDLE_MS
                    else -> RETRY_MS
                },
            )
        }
        return if (service.stop()) 0 else 1
    }
}

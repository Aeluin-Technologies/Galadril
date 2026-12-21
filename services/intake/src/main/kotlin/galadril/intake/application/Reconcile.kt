package galadril.intake.application

import galadril.intake.domain.Assignment
import galadril.intake.domain.Desired

/**
 * Reconciles the private routes of one isolated worker with each authoritative snapshot.
 *
 * Invariant: Obsolete generations retire before a new lease starts. Only the current poll may dispatch.
 * Errors: An unavailable or inconsistent snapshot retires all routes. Failed stops remain tracked.
 * Safety: The worker invokes this service synchronously and never reenters it from a port.
 */
public class Reconcile(
    private val port: SourcePort,
) {
    private val live: MutableMap<String, Assignment> = LinkedHashMap()
    private var cleanupRequired = false
    private var latest: Desired? = null

    /**
     * Run one poll to completion before accepting further work.
     *
     * Invariant: The entire snapshot is checked before dispatching its single optional lease.
     * Errors: Failure to remove any obsolete route fences dispatch.
     * Safety: The worker must stop on unexpected exceptions and release its route context.
     */
    @Synchronized
    public fun poll(): Cycle {
        if (cleanupRequired && !stop()) return Cycle.FAILED
        val cycle = applySnapshot(port.poll())
        cleanupRequired = cycle == Cycle.FAILED
        return cycle
    }

    private fun applySnapshot(items: List<Assignment>?): Cycle {
        if (items == null) return retire(Cycle.RETRY)
        val desired = Desired.parse(items)
        return when {
            desired == null || desired.regresses(latest) -> retire(Cycle.DENIED)
            else -> {
                latest = desired
                if (prune(desired)) dispatch(desired.lease) else Cycle.FAILED
            }
        }
    }

    /**
     * Retire all remaining routes after work has quiesced.
     *
     * Invariant: Even after one failed removal every other stop is attempted.
     * Errors: Returns false while the worker still owns an unconfirmed route.
     * Safety: Safe to repeat during supervised teardown.
     */
    @Synchronized
    public fun stop(): Boolean {
        val clean = prune(null)
        cleanupRequired = !clean
        return clean
    }

    private fun retire(reason: Cycle): Cycle = if (stop()) reason else Cycle.FAILED

    private fun prune(desired: Desired?): Boolean {
        val routes = live.values.iterator()
        var clean = true
        while (routes.hasNext()) {
            val running = routes.next()
            val next = desired?.find(running.id)
            if (next == null || next.version != running.version || next.probe) {
                if (port.remove(running.id)) routes.remove() else clean = false
            }
        }
        return clean
    }

    private fun dispatch(job: Assignment?): Cycle {
        if (job == null) return Cycle.IDLE

        live[job.id] = job
        val result = port.acquire(job)
        val cycle = settle(job, result)
        return when {
            !job.probe && (cycle == Cycle.ACQUIRED || cycle == Cycle.IDLE) -> cycle
            !port.remove(job.id) -> Cycle.FAILED
            else -> {
                live -= job.id
                cycle
            }
        }
    }

    private fun settle(
        job: Assignment,
        result: Capture,
    ): Cycle =
        when {
            !port.finish(job, result) -> Cycle.RETRY
            result == Capture.SUCCESS -> Cycle.ACQUIRED
            result == Capture.ABSENT -> Cycle.IDLE
            result == Capture.RETRY -> Cycle.RETRY
            result == Capture.REJECTED -> Cycle.DENIED
            else -> Cycle.FAILED
        }
}

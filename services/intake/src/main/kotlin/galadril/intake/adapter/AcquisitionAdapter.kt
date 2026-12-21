package galadril.intake.adapter

import galadril.acquisition.Absent
import galadril.acquisition.Control
import galadril.acquisition.Job
import galadril.acquisition.Observation
import galadril.acquisition.Rejected
import galadril.acquisition.Routes
import galadril.intake.application.Capture
import galadril.intake.application.SourcePort
import galadril.intake.domain.Assignment
import galadril.intake.domain.Desired
import galadril.telemetry.ConnectorMeters
import java.io.IOException

private const val CAPACITY = 32
private const val WORKER_FAMILY = "infrastructure"

private fun Capture.wireName(): String =
    when {
        this == Capture.SUCCESS -> "success"
        this == Capture.ABSENT -> "absent"
        this == Capture.REJECTED -> "rejected"
        this == Capture.ERROR -> "error"
        else -> "retry"
    }

private fun assignment(job: Job): Assignment? {
    val id: String? = job.id()
    val token: String? = job.token()
    if (id == null || token == null) return null
    return Assignment.parse(id, job.version(), token.isNotEmpty(), job.probe())
}

private class Attempt(
    private val assignment: Assignment,
    val lease: Job,
) {
    /**
     * Monotonic start of this read.
     *
     * Invariant: Only elapsed differences have meaning.
     * Errors: The value is local to this process.
     * Safety: Never export the clock reading itself.
     */
    val started = System.nanoTime()

    /**
     * Payload waiting for settlement.
     *
     * Invariant: Only a successful non-probe read owns an item.
     * Errors: Failed reads leave the reference empty.
     * Safety: Release before any new poll.
     */
    var observation: Observation? = null

    /**
     * Outcome of the current attempt.
     *
     * Invariant: The initial error remains until a reader returns.
     * Errors: An exception aborts the acquisition.
     * Safety: The outcome carries no diagnostics.
     */
    var result = Capture.ERROR

    /**
     * Check settlement provenance.
     *
     * Invariant: The same assignment and result must be supplied.
     * Errors: Returns false for a stale or substituted outcome.
     * Safety: Never compare or log lease values.
     */
    fun matches(
        job: Assignment,
        expected: Capture,
    ): Boolean = job === assignment && expected == result
}

private class RouteStates(
    private val meters: ConnectorMeters,
) {
    private val active = mutableMapOf<String, Long>()
    private var failed: Map<String, Long> = emptyMap()
    private var desired: List<Assignment> = emptyList()

    /**
     * Replace the desired route counts.
     *
     * Invariant: A failure belongs only to its original generation.
     * Errors: An unavailable snapshot has no desired assignments.
     * Safety: No credentials enter the gauges.
     */
    fun update(items: List<Assignment>) {
        desired = items
        val retained = mutableMapOf<String, Long>()
        for (item in items) {
            if (failed[item.id] == item.version) retained[item.id] = item.version
        }
        failed = retained
        publish()
    }

    /**
     * Classify the last attempt for this route.
     *
     * Invariant: A route is either active or failed.
     * Errors: Unconfirmed settlement leaves a failed route.
     * Safety: Only aggregate counts are exported.
     */
    fun completed(
        job: Assignment,
        healthy: Boolean,
    ) {
        if (healthy) {
            active[job.id] = job.version
            failed -= job.id
        } else {
            active -= job.id
            failed += job.id to job.version
        }
        publish()
    }

    /**
     * Observe a successful stop.
     *
     * Invariant: A removed route is never active.
     * Errors: Preserve failures until the next generation or recovery.
     * Safety: Only a confirmed stop may clear the active flag.
     */
    fun removed(id: String) {
        active -= id
        publish()
    }

    private fun publish() {
        var pending = 0
        for (item in desired) {
            if (!item.probe && item.id !in failed && active[item.id] != item.version) pending += 1
        }
        meters.routes(active.size, failed.size, 0, pending)
    }
}

/**
 * Binds a worker's authenticated snapshot to one synchronous read and its settlement.
 *
 * Invariant: The exact assignment returned by the current poll consumes its lease once.
 * Errors: Expected I/O failures remain distinct from rejection and absence.
 * Safety: Confine this adapter to one supervisor thread and never retain its observations.
 *
 * @constructor Borrows the isolated worker's control client, routes and managed meters.
 */
public class AcquisitionAdapter(
    private val control: Control,
    private val routes: Routes,
    private val meters: ConnectorMeters,
) : SourcePort {
    private val snapshot = mutableMapOf<Assignment, Job>()
    private val states = RouteStates(meters)
    private var attempt: Attempt? = null
    private var disconnected = false

    /**
     * Replace the prior snapshot and its credentials before requesting new work.
     *
     * Invariant: Only a complete valid snapshot can supply an executable lease.
     * Errors: Unavailable control returns null and causes retirement through reconciliation.
     * Safety: No connection coordinates cross the application port.
     */
    override fun poll(): List<Assignment>? {
        snapshot.clear()
        attempt = null
        val assignments =
            try {
                val jobs: List<Job>? = control.poll()
                if (jobs == null) null else receive(jobs)
            } catch (_: IOException) {
                null
            }
        if (assignments == null) {
            disconnected = true
            meters.event(WORKER_FAMILY, "failed")
            states.update(emptyList())
        }
        return assignments
    }

    private fun receive(jobs: List<Job>): List<Assignment>? {
        val assignments = mutableListOf<Assignment>()
        for (job in jobs) {
            val item = assignment(job) ?: return null
            assignments += item
        }
        if (Desired.parse(assignments) == null) {
            states.update(emptyList())
        } else {
            accept(jobs, assignments)
        }
        return assignments
    }

    private fun accept(
        jobs: List<Job>,
        assignments: List<Assignment>,
    ) {
        if (disconnected) meters.event(WORKER_FAMILY, "reconnect")
        disconnected = false
        if (jobs.size == CAPACITY) meters.event(WORKER_FAMILY, "saturated")
        for (index in assignments.indices) {
            if (assignments[index].leased) snapshot[assignments[index]] = jobs[index]
        }
        states.update(assignments)
    }

    /**
     * Retire the old generation even if the latest snapshot contains a new one.
     *
     * Invariant: Removal does not consume any new assignment.
     * Errors: Unconfirmed removal blocks further work. Unsafe teardown propagates.
     * Safety: The caller must fence the context on unexpected failure.
     */
    override fun remove(id: String): Boolean =
        try {
            routes.remove(id)
            states.removed(id)
            true
        } catch (_: IOException) {
            false
        }

    /**
     * Consume one assignment and retain only an eligible observation for settlement.
     *
     * Invariant: A stale or duplicate invocation never reaches Camel.
     * Errors: Cancellation and unexpected reader faults propagate to the supervisor.
     * Safety: Probe bytes are discarded before returning.
     */
    override fun acquire(job: Assignment): Capture {
        val lease = snapshot.remove(job) ?: return Capture.ERROR
        val read = Attempt(job, lease)
        meters.event(lease.family(), "admitted")
        try {
            read.result = capture(read)
        } finally {
            if (read.result == Capture.ERROR) {
                meters.duration(lease.family(), read.result.wireName(), System.nanoTime() - read.started)
                meters.event(lease.family(), "failed")
                states.completed(job, false)
            }
        }
        attempt = read
        return read.result
    }

    private fun capture(read: Attempt): Capture =
        try {
            val observation: Observation? = routes.acquire(read.lease)
            if (!read.lease.probe()) read.observation = observation
            if (observation == null) Capture.ERROR else Capture.SUCCESS
        } catch (_: Absent) {
            Capture.ABSENT
        } catch (_: Rejected) {
            Capture.REJECTED
        } catch (_: IOException) {
            Capture.RETRY
        }

    /**
     * Submit one result and observe the full read and confirmation interval.
     *
     * Invariant: Only the original assignment and matching outcome can be settled.
     * Errors: A missing confirmation prevents successful delivery accounting.
     * Safety: Detach the observation and lease before the control call can fail.
     */
    override fun finish(
        job: Assignment,
        result: Capture,
    ): Boolean {
        val read = attempt
        attempt = null
        if (read == null || !read.matches(job, result)) return false
        val confirmed =
            try {
                control.finish(read.lease, result.wireName(), read.observation)
                true
            } catch (_: IOException) {
                false
            }
        record(read, confirmed)
        states.completed(job, confirmed && (result == Capture.SUCCESS || result == Capture.ABSENT))
        return confirmed
    }

    private fun record(
        read: Attempt,
        confirmed: Boolean,
    ) {
        val family: String? = read.lease.family()
        val outcome = if (confirmed) read.result else Capture.RETRY
        meters.duration(family, outcome.wireName(), System.nanoTime() - read.started)
        when {
            outcome == Capture.SUCCESS -> meters.event(family, if (read.lease.probe()) "probe" else "delivered")
            outcome == Capture.REJECTED -> meters.event(family, "rejected")
            outcome != Capture.ABSENT -> meters.event(family, "failed")
        }
    }
}

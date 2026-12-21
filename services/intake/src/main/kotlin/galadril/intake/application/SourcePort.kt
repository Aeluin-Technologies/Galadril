package galadril.intake.application

import galadril.intake.domain.Assignment

/**
 * Result of one bounded connector read.
 *
 * Invariant: Only success can carry an observation.
 * Errors: Absence, rejection and dependency failure are distinct.
 * Safety: No connector diagnostics or data escape through this type.
 */
public enum class Capture {
    /**
     * A read completed with valid data.
     *
     * Invariant: The observation satisfies the worker quota.
     * Errors: Settlement can still fail.
     * Safety: A probe discards the data.
     */
    SUCCESS,

    /**
     * No item was available.
     *
     * Invariant: The connector completed its check.
     * Errors: Transport failures are reported separately.
     * Safety: No observation may be submitted.
     */
    ABSENT,

    /**
     * A transient read failure.
     *
     * Invariant: The attempt is finished.
     * Errors: A new lease is required for a retry.
     * Safety: No observation may be submitted.
     */
    RETRY,

    /**
     * The result violates the read contract.
     *
     * Invariant: Invalid data cannot enter ingestion.
     * Errors: The rejection must be reported.
     * Safety: The result remains private to the worker.
     */
    REJECTED,

    /**
     * A terminal connector failure.
     *
     * Invariant: No valid observation exists.
     * Errors: Requires supervisory handling.
     * Safety: No raw failure detail is retained.
     */
    ERROR,
}

/**
 * Summary of one reconciliation cycle.
 *
 * Invariant: A cycle can acquire at most one observation.
 * Errors: Settlement uncertainty always prevents a success result.
 * Safety: The summary conveys no reusable authority.
 */
public enum class Cycle {
    /**
     * No observation is due or available.
     *
     * Invariant: The snapshot was accepted.
     * Errors: An unavailable poll is never idle.
     * Safety: No active lease is retained.
     */
    IDLE,

    /**
     * Gateway accepted a successful read or probe.
     *
     * Invariant: The lease was settled.
     * Errors: Downstream delivery remains independently governed.
     * Safety: A successful probe never publishes data.
     */
    ACQUIRED,

    /**
     * An operation is unavailable or unconfirmed.
     *
     * Invariant: Recovery starts with a new poll.
     * Errors: A prior submission might have succeeded.
     * Safety: Do not replay the previous lease.
     */
    RETRY,

    /**
     * The snapshot was invalid or the connector rejected its result.
     *
     * Invariant: No rejected data is submitted for ingestion.
     * Errors: The worker must obtain a fresh snapshot.
     * Safety: Local rejection does not establish a Gateway access decision.
     */
    DENIED,

    /**
     * Cleanup or the connector failed.
     *
     * Invariant: No additional work can run during this cycle.
     * Errors: The supervisor must ensure resources are released.
     * Safety: A failed removal remains tracked for shutdown.
     */
    FAILED,
}

/**
 * Control and route effects of one authenticated tenant worker.
 *
 * Invariant: One poll binds all operations to the same worker and replica.
 * Errors: Typed failures permit reconciliation. Unexpected failures propagate to supervision.
 * Safety: Confine each adapter to one worker. Never permit a concurrent read or reuse a lease.
 */
public interface SourcePort {
    /**
     * Retrieve the complete desired state and any current lease.
     *
     * Invariant: The adapter validates immutable profiles before returning the snapshot.
     * Errors: Returns null when the authenticated snapshot cannot be obtained.
     * Safety: Invalidate all previous grants before requesting new ones.
     */
    public fun poll(): List<Assignment>?

    /**
     * Stop and remove the named route.
     *
     * Invariant: A successful removal leaves no runnable route.
     * Errors: Returns false for unconfirmed cleanup.
     * Safety: Repeated removal must be idempotent.
     */
    public fun remove(id: String): Boolean

    /**
     * Materialize the approved route and read under its current lease.
     *
     * Invariant: Only the leased generation may be used.
     * Errors: Classify expected failures without exposing connector details.
     * Safety: Return only after synchronous work stops. Discard probe data immediately.
     */
    public fun acquire(job: Assignment): Capture

    /**
     * Report the result and conditionally transfer captured data to Gateway.
     *
     * Invariant: Only a successful non-probe read may include an observation.
     * Errors: Returns false without confirmation. Do not retry under this lease.
     * Safety: Discard any remaining data and lease even after failure.
     */
    public fun finish(
        job: Assignment,
        result: Capture,
    ): Boolean
}

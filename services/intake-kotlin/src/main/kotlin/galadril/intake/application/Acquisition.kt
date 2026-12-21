package galadril.intake.application

import galadril.intake.domain.Delivery
import galadril.intake.domain.Publication
import galadril.intake.domain.Tenant

/**
 * Gateway journal operations for one attempt.
 *
 * Invariant: Read precedes preparation and publication reservations.
 * Errors: A failed operation prevents settlement.
 * Safety: The original storage evidence is retained across every phase.
 */
public enum class Phase {
    /**
     * Reserve a conditional read and obtain the immutable route.
     *
     * Invariant: The object has verified storage evidence.
     * Errors: A denied read terminates the object.
     * Safety: Only the returned route may be resolved.
     */
    READ,

    /**
     * Recheck authority before the next bounded delivery window.
     *
     * Invariant: All records have been prepared.
     * Errors: Revocation stops all remaining sends.
     * Safety: Each grant has a bounded delivery window.
     */
    PUBLISH,

    /**
     * Close an invalid object before sending any observations.
     *
     * Invariant: The verified record violates the writer contract.
     * Errors: Missing confirmation requires replay.
     * Safety: No frame can have been sent.
     */
    REJECTED,

    /**
     * Confirm delivery after the last broker acknowledgment.
     *
     * Invariant: Every record has been acknowledged.
     * Errors: Lost replies require a new attempt.
     * Safety: A receipt never authorizes another send.
     */
    PUBLISHED,
}

/**
 * Settlement instruction for the entire input notification.
 *
 * Invariant: Only a fully settled notification can advance its offset.
 * Errors: Any uncertain result requires replay.
 * Safety: The caller owns durable acknowledgment.
 */
public enum class Outcome {
    /**
     * All objects reached a terminal decision.
     *
     * Invariant: All siblings have reached terminal states.
     * Errors: An offset commit can still fail.
     * Safety: Only the current notification may be acknowledged.
     */
    SETTLED,

    /**
     * Stop before acknowledging this or any later offset.
     *
     * Invariant: At least one result is uncertain.
     * Errors: Replay may repeat prior effects.
     * Safety: The consumer must stop before any later commit.
     */
    RETRY,

    /**
     * The notification violates the input envelope bounds.
     *
     * Invariant: The candidate has not reached the connector.
     * Errors: An empty or oversized payload prevents settlement.
     * Safety: The payload is never included in the outcome.
     */
    INVALID_INPUT,

    /**
     * A returned count or identity contradicts the attempt contract.
     *
     * Invariant: An inconsistent result cannot authorize further effects for this object.
     * Errors: The entire notification requires replay.
     * Safety: No tenant or publication coordinates escape through this outcome.
     */
    INVALID_RESULT,

    /**
     * A grant, delivery window or notification exceeded its time budget.
     *
     * Invariant: A late decision cannot settle the notification.
     * Errors: Earlier effects may require idempotent replay.
     * Safety: Expired reservations never authorize another send.
     */
    DEADLINE_EXCEEDED,
}

/**
 * Resolution of immutable evidence before read admission.
 *
 * Invariant: A candidate tenant exists only for a bound object.
 * Errors: Failed inspection differs from confirmed retirement.
 * Safety: No notification field constitutes authorization.
 */
public sealed interface Inspection {
    /**
     * Storage supplied the facts needed for read admission.
     *
     * Invariant: The tenant is bound to the exact object.
     * Errors: Other outcomes carry no tenant.
     * Safety: Gateway must independently authorize the read.
     *
     * @property tenant Scope from verified storage metadata.
     */
    public class Found(
        public val tenant: Tenant,
    ) : Inspection

    /**
     * Confirmed permanent absence.
     *
     * Invariant: The storage contract proves retirement.
     * Errors: Ambiguous absence must produce [Unavailable].
     * Safety: No read or delivery is permitted.
     */
    public object Retired : Inspection

    /**
     * No trustworthy object state.
     *
     * Invariant: The attempt cannot proceed.
     * Errors: Requires replay of the notification.
     * Safety: Must never cause a commit.
     */
    public object Unavailable : Inspection
}

/**
 * Live grant or terminal receipt for a single phase.
 *
 * Invariant: Grants carry all immutable publication coordinates.
 * Errors: Loss of authority differs from loss of communication.
 * Safety: Only Gateway can issue a decision.
 */
public sealed interface Decision {
    /**
     * Authorized phase or confirmed transition.
     *
     * Invariant: The route is scoped to the current object.
     * Errors: A changed route invalidates the attempt.
     * Safety: The grant is never reusable across phases.
     *
     * @property publication Returned deployment and source.
     */
    public class Granted(
        public val publication: Publication,
    ) : Decision

    /**
     * Explicit terminal response without a grant.
     *
     * Invariant: The attempt stops immediately.
     * Errors: A timeout cannot yield this outcome.
     * Safety: No further side effects are allowed for this object.
     */
    public object Denied : Decision

    /**
     * Unconfirmed authorization state.
     *
     * Invariant: The attempt stops without settlement.
     * Errors: Requires replay with fresh admission.
     * Safety: No publication can use a previous grant.
     */
    public object Unavailable : Decision
}

/**
 * Complete preparation of a conditional read.
 *
 * Invariant: Every record must validate before reserving publication.
 * Errors: Only definitive invalid data can trigger a rejection receipt.
 * Safety: No unverified data is released.
 */
public sealed interface Preparation {
    /**
     * The entire bounded batch is buffered.
     *
     * Invariant: Every record has been encoded against its selected writer.
     * Errors: The application independently checks the reported count.
     * Safety: Buffers remain private to the attempt until delivery.
     *
     * @property count Number of observations reported by the codec.
     */
    public class Ready(
        public val count: Int,
    ) : Preparation

    /**
     * Verified content violates the record contract.
     *
     * Invariant: No record has been sent.
     * Errors: Requires a rejection receipt from Gateway.
     * Safety: Integrity failures cannot produce this outcome.
     */
    public object Invalid : Preparation

    /**
     * Preparation could not be confirmed.
     *
     * Invariant: The attempt must stop.
     * Errors: Preserves transient, integrity and dependency failures for replay.
     * Safety: Never infer a terminal rejection.
     */
    public object Unavailable : Preparation
}

/**
 * Source connector retaining private evidence for one sequential lane.
 *
 * Invariant: Each inspection starts a fresh attempt and invalidates prior buffers.
 * Errors: Typed failures preserve the difference between retirement and retry.
 * Safety: A single caller owns the connector. Never retain evidence across attempts.
 */
public interface Acquisition {
    /**
     * Decode the complete notification before exposing any candidate.
     *
     * Invariant: The count includes invalid siblings needing a failure decision.
     * Errors: Returns null for a malformed envelope or unavailable connector.
     * Safety: The payload is untrusted and borrowed for this call.
     */
    public fun open(payload: ByteArray): Int?

    /**
     * Bind authoritative metadata for the indexed candidate.
     *
     * Invariant: The index refers to the current notification.
     * Errors: Only confirmed absence permits retirement.
     * Safety: No content may be read yet.
     */
    public fun inspect(index: Int): Inspection

    /**
     * Request the indicated journal operation.
     *
     * Invariant: Reuses the same attempt and original evidence.
     * Errors: Ambiguous responses are unavailable.
     * Safety: Never substitutes a renewed locator into the original evidence.
     */
    public fun permit(phase: Phase): Decision

    /**
     * Resolve the exact route of the current read grant.
     *
     * Invariant: The selected source is unique.
     * Errors: Returns null for absent, conflicting or unavailable deployments.
     * Safety: No latest revision fallback.
     */
    public fun resolve(): Publication?

    /**
     * Read conditionally, verify integrity and encode the complete batch.
     *
     * Invariant: All frames fit the individual and aggregate byte budgets.
     * Errors: Separates invalid records from dependency failures.
     * Safety: The connector retains exclusive ownership until [next].
     */
    public fun prepare(): Preparation

    /**
     * Sign and transfer one observation in preparation order.
     *
     * Invariant: A live reservation covers this frame.
     * Errors: Returns null if the next delivery cannot be produced.
     * Safety: No caller-supplied bytes enter the signer.
     */
    public fun next(): Delivery?
}

/**
 * Acknowledged output boundary.
 *
 * Invariant: Each invocation represents a single send.
 * Errors: Uncertain delivery must fail the attempt.
 * Safety: The publisher must preserve all signed bytes.
 */
public fun interface Publisher {
    /**
     * Send exactly the supplied delivery.
     *
     * Invariant: Success requires broker acknowledgment.
     * Errors: Returns false for failed or uncertain delivery.
     * Safety: Takes exclusive ownership of the frame.
     */
    public fun publish(delivery: Delivery): Boolean
}

/**
 * Monotonic time for publication windows.
 *
 * Invariant: Readings belong to a single time base.
 * Errors: Clock failures abort processing.
 * Safety: No wall clock adjustment can extend a window.
 */
public fun interface Clock {
    /**
     * Sample elapsed nanoseconds from an arbitrary origin.
     *
     * Invariant: Differences are valid for intervals below half the counter range.
     * Errors: Unexpected failures propagate to supervision.
     * Safety: Use differences only, including across signed wraparound.
     */
    public fun nanos(): Long
}

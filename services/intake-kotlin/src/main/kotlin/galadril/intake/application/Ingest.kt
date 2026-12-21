package galadril.intake.application

import galadril.intake.domain.Publication
import galadril.intake.domain.Tenant

private const val MAX_NOTIFICATION_BYTES = 1_048_576
private const val MAX_RECORDS = 50_000
private const val WINDOW_RECORDS = 32
private const val WINDOW_NANOS = 1_000_000_000L
private const val GRANT_REQUEST_NANOS = 30_000_000_000L
private const val ATTEMPT_NANOS = 3_000_000_000_000L

/**
 * Processes each object independently and settles the input as a unit.
 *
 * Invariant: Read admission and complete preparation precede every publication.
 * Errors: Uncertain acknowledgments require replay, which may repeat stable observation keys.
 * Safety: Confine one instance and its ports to a single blocking worker.
 */
public class Ingest(
    private val source: Acquisition,
    private val publisher: Publisher,
    private val clock: Clock,
) {
    private var started = 0L

    /**
     * Consume one notification, including all siblings after a typed failure.
     *
     * Invariant: A tombstone or empty candidate set has no effect.
     * Errors: A failed object prevents settlement even when later siblings succeed.
     * Safety: Unexpected failures and cancellation escape to the owner without acknowledgment.
     */
    public fun consume(payload: ByteArray?): Outcome =
        when {
            payload == null -> Outcome.SETTLED
            payload.size !in 1..MAX_NOTIFICATION_BYTES -> Outcome.RETRY
            else -> {
                started = clock.nanos()
                processObjects(source.open(payload))
            }
        }

    private fun expired(): Boolean = clock.nanos() - started >= ATTEMPT_NANOS

    private fun processObjects(count: Int?): Outcome {
        // Even a malformed JSON array element occupies at least one byte.
        if (count == null || count !in 0..MAX_NOTIFICATION_BYTES) return Outcome.RETRY

        var outcome = Outcome.SETTLED
        for (index in 0 until count) {
            if (expired()) break
            if (attempt(source.inspect(index)) == Outcome.RETRY) outcome = Outcome.RETRY
        }
        return if (expired()) Outcome.RETRY else outcome
    }

    private fun attempt(inspection: Inspection): Outcome =
        when (inspection) {
            is Inspection.Found -> admit(inspection.tenant)
            Inspection.Retired -> Outcome.SETTLED
            Inspection.Unavailable -> Outcome.RETRY
        }

    private fun admit(tenant: Tenant): Outcome =
        when (val decision = source.permit(Phase.READ)) {
            Decision.Denied -> Outcome.SETTLED
            Decision.Unavailable -> Outcome.RETRY
            is Decision.Granted -> prepare(tenant, decision.publication)
        }

    private fun prepare(
        tenant: Tenant,
        pin: Publication,
    ): Outcome {
        if (tenant.value != pin.tenant.value || !resolved(pin)) return Outcome.RETRY

        return when (val batch = source.prepare()) {
            Preparation.Unavailable -> Outcome.RETRY
            Preparation.Invalid -> confirm(pin, Phase.REJECTED) ?: Outcome.SETTLED
            is Preparation.Ready -> if (batch.count in 1..MAX_RECORDS) deliver(pin, batch.count) else Outcome.RETRY
        }
    }

    private fun resolved(pin: Publication): Boolean {
        val route = source.resolve()
        return route != null && pin.sameRoute(route)
    }

    private fun deliver(
        pin: Publication,
        count: Int,
    ): Outcome {
        var checked = 0L
        var interrupted: Outcome? = null
        for (ordinal in 0 until count) {
            if (ordinal % WINDOW_RECORDS == 0 || clock.nanos() - checked >= WINDOW_NANOS) {
                val requested = clock.nanos()
                interrupted = confirm(pin, Phase.PUBLISH)
                checked = clock.nanos()
                if (checked - requested >= GRANT_REQUEST_NANOS) {
                    interrupted = Outcome.RETRY
                }
                if (interrupted != null) break
            }
            if (!send(pin, checked)) return Outcome.RETRY
        }
        return interrupted ?: confirm(pin, Phase.PUBLISHED) ?: Outcome.SETTLED
    }

    private fun send(
        pin: Publication,
        checked: Long,
    ): Boolean {
        val frame = source.next() ?: return false
        return pin.sameRoute(frame.publication) &&
            !expired() &&
            clock.nanos() - checked < WINDOW_NANOS &&
            publisher.publish(frame)
    }

    /** Only an exact grant allows the current attempt to continue. */
    private fun confirm(
        pin: Publication,
        phase: Phase,
    ): Outcome? =
        when (val grant = source.permit(phase)) {
            Decision.Denied -> Outcome.SETTLED
            Decision.Unavailable -> Outcome.RETRY
            is Decision.Granted -> if (pin.sameRoute(grant.publication)) null else Outcome.RETRY
        }
}

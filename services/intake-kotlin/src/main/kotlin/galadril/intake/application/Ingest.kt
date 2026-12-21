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
     * Errors: The first failed object determines the cause even if later siblings fail differently.
     * Safety: Unexpected failures and cancellation escape to the owner without acknowledgment.
     */
    public fun consume(payload: ByteArray?): Outcome =
        when {
            payload == null -> Outcome.SETTLED
            payload.size !in 1..MAX_NOTIFICATION_BYTES -> Outcome.INVALID_INPUT
            else -> {
                started = clock.nanos()
                val count = source.open(payload)
                if (count == null) Outcome.RETRY else processObjects(count)
            }
        }

    private fun expired(): Boolean = clock.nanos() - started >= ATTEMPT_NANOS

    private fun processObjects(count: Int): Outcome {
        // Even a malformed JSON array element occupies at least one byte.
        if (count !in 0..MAX_NOTIFICATION_BYTES) return Outcome.INVALID_RESULT

        var outcome = Outcome.SETTLED
        for (index in 0 until count) {
            if (expired()) break
            val result = attempt(source.inspect(index))
            if (outcome == Outcome.SETTLED) outcome = result
        }
        return if (outcome == Outcome.SETTLED && expired()) Outcome.DEADLINE_EXCEEDED else outcome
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
            is Decision.Granted -> resolve(tenant, decision.publication)
        }

    private fun resolve(
        tenant: Tenant,
        pin: Publication,
    ): Outcome {
        if (tenant.value != pin.tenant.value) return Outcome.INVALID_RESULT
        val route = source.resolve()
        return when {
            route == null -> Outcome.RETRY
            !pin.sameRoute(route) -> Outcome.INVALID_RESULT
            else -> prepare(pin)
        }
    }

    private fun prepare(pin: Publication): Outcome =
        when (val batch = source.prepare()) {
            Preparation.Unavailable -> Outcome.RETRY
            Preparation.Invalid -> confirm(pin, Phase.REJECTED) ?: Outcome.SETTLED
            is Preparation.Ready -> {
                if (batch.count in 1..MAX_RECORDS) deliver(pin, batch.count) else Outcome.INVALID_RESULT
            }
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
                    interrupted = Outcome.DEADLINE_EXCEEDED
                }
                if (interrupted != null) break
            }
            val sent = send(pin, checked)
            if (sent != Outcome.SETTLED) return sent
        }
        return interrupted ?: confirm(pin, Phase.PUBLISHED) ?: Outcome.SETTLED
    }

    private fun send(
        pin: Publication,
        checked: Long,
    ): Outcome {
        val frame = source.next() ?: return Outcome.RETRY
        return when {
            !pin.sameRoute(frame.publication) -> Outcome.INVALID_RESULT
            expired() || clock.nanos() - checked >= WINDOW_NANOS -> Outcome.DEADLINE_EXCEEDED
            publisher.publish(frame) -> Outcome.SETTLED
            else -> Outcome.RETRY
        }
    }

    /** Only an exact grant allows the current attempt to continue. */
    private fun confirm(
        pin: Publication,
        phase: Phase,
    ): Outcome? =
        when (val grant = source.permit(phase)) {
            Decision.Denied -> Outcome.SETTLED
            Decision.Unavailable -> Outcome.RETRY
            is Decision.Granted -> if (pin.sameRoute(grant.publication)) null else Outcome.INVALID_RESULT
        }
}

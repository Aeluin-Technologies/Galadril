package galadril.intake

import galadril.intake.application.Acquisition
import galadril.intake.application.Clock
import galadril.intake.application.Decision
import galadril.intake.application.Ingest
import galadril.intake.application.Inspection
import galadril.intake.application.Outcome
import galadril.intake.application.Phase
import galadril.intake.application.Preparation
import galadril.intake.application.Publisher
import galadril.intake.domain.Delivery
import galadril.intake.domain.Publication
import io.kotest.common.ExperimentalKotest
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertSame
import org.junit.jupiter.api.Test

private class Attempt :
    Acquisition,
    Publisher,
    Clock {
    val calls = mutableListOf<String>()
    var objects: Int? = 1
    var inspectAt: (Int) -> Inspection = { Inspection.Found(publication().tenant) }
    var answer: (Phase) -> Decision = { Decision.Granted(publication()) }
    var resolved: Publication? = publication()
    var prepared: Preparation = Preparation.Ready(1)
    var delivery: Delivery? = frame()
    var sent = 0
    var acknowledge = true
    var now = 0L
    var elapsed = 0L
    var latency = 0L
    var signing = 0L

    fun consume(payload: ByteArray? = byteArrayOf(42)): Outcome = Ingest(this, this, this).consume(payload)

    override fun open(payload: ByteArray): Int? {
        calls += "open ${payload.size}"
        return objects
    }

    override fun inspect(index: Int): Inspection {
        calls += "inspect $index"
        return inspectAt(index)
    }

    override fun permit(phase: Phase): Decision {
        calls += phase.name
        now += latency
        return answer(phase)
    }

    override fun resolve(): Publication? {
        calls += "resolve"
        return resolved
    }

    override fun prepare(): Preparation {
        calls += "prepare"
        return prepared
    }

    override fun next(): Delivery? {
        calls += "next"
        now += signing
        return delivery
    }

    override fun publish(delivery: Delivery): Boolean {
        assertSame(this.delivery, delivery)
        calls += "send"
        now += elapsed
        sent += 1
        return acknowledge
    }

    override fun nanos(): Long = now
}

private val read = listOf("open 1", "inspect 0", "READ")
private val prepare = read + listOf("resolve", "prepare")
private val publish = prepare + "PUBLISH"

internal class IngestTest {
    @Test
    fun limitsTheWholeEnvelopeBeforeEffects() {
        val attempt = Attempt()
        assertEquals(Outcome.SETTLED, attempt.consume(null))
        assertEquals(Outcome.INVALID_INPUT, attempt.consume(ByteArray(0)))
        assertEquals(Outcome.INVALID_INPUT, attempt.consume(ByteArray(1_048_577)))
        assertEquals(emptyList<String>(), attempt.calls)
        for (invalid in listOf(null, -1, 1_048_577)) {
            attempt.objects = invalid
            assertEquals(if (invalid == null) Outcome.RETRY else Outcome.INVALID_RESULT, attempt.consume())
        }
        attempt.objects = 0
        assertEquals(Outcome.SETTLED, attempt.consume(ByteArray(1_048_576)))
        assertEquals(listOf("open 1", "open 1", "open 1", "open 1048576"), attempt.calls)
        attempt.objects = 4097
        attempt.inspectAt = { Inspection.Retired }
        assertEquals(Outcome.SETTLED, attempt.consume())
        assertEquals("inspect 4096", attempt.calls.last())
        attempt.objects = 1
        assertEquals(Outcome.SETTLED, attempt.consume())
        assertEquals("inspect 0", attempt.calls.last())
        attempt.objects = 1_048_576
        attempt.calls.clear()
        attempt.inspectAt = {
            attempt.now += 3_000_000_000_000L
            Inspection.Retired
        }
        assertEquals(Outcome.DEADLINE_EXCEEDED, attempt.consume())
        assertEquals(listOf("open 1", "inspect 0"), attempt.calls)
    }

    @Test
    fun neverSendsAFrameReturnedAfterTheReservationWindow() {
        for (delay in listOf(999_999_999L, 1_000_000_000L, 61_000_000_000L)) {
            val attempt = Attempt()
            attempt.now = Long.MAX_VALUE - 100
            attempt.signing = delay
            if (delay < 1_000_000_000L) {
                assertEquals(Outcome.SETTLED, attempt.consume())
                assertEquals(1, attempt.sent)
            } else {
                assertEquals(Outcome.DEADLINE_EXCEEDED, attempt.consume())
                assertEquals(publish + "next", attempt.calls)
                attempt.answer = { Decision.Denied }
                assertEquals(Outcome.SETTLED, attempt.consume())
                assertEquals(0, attempt.sent)
            }
        }
    }

    @Test
    fun refusesDelayedGrantsAndBoundsTheWholePollBeforeAnotherEffect() {
        val slow = Attempt()
        slow.latency = 30_000_000_000L
        assertEquals(Outcome.DEADLINE_EXCEEDED, slow.consume())
        assertEquals(publish, slow.calls)
        slow.latency -= 1L
        assertEquals(Outcome.SETTLED, slow.consume())

        val batch = Attempt()
        batch.objects = 2
        batch.elapsed = 3_000_000_000_000L
        assertEquals(Outcome.DEADLINE_EXCEEDED, batch.consume())
        assertEquals(1, batch.sent)
        assertEquals(publish + listOf("next", "send", "PUBLISHED"), batch.calls)
        val paused = Attempt()
        paused.answer = {
            if (it == Phase.READ) paused.now += 3_000_000_000_000L
            Decision.Granted(publication())
        }
        assertEquals(Outcome.DEADLINE_EXCEEDED, paused.consume())
        assertEquals(0, paused.sent)
        val limit = Attempt()
        limit.now = Long.MAX_VALUE - 100
        limit.elapsed = 2_999_999_999_999L
        assertEquals(Outcome.SETTLED, limit.consume())
        limit.elapsed += 1
        assertEquals(Outcome.DEADLINE_EXCEEDED, limit.consume())
    }

    @Test
    fun retainsTheFirstFailureWhenSiblingsFailDifferently() {
        val attempt = Attempt()
        attempt.objects = 3
        attempt.inspectAt = {
            when (it) {
                0 -> Inspection.Found(publication(tenant = "bob").tenant)
                1 -> Inspection.Unavailable
                else -> {
                    attempt.now += 3_000_000_000_000L
                    Inspection.Retired
                }
            }
        }
        assertEquals(Outcome.INVALID_RESULT, attempt.consume())
        assertEquals(read + listOf("inspect 1", "inspect 2"), attempt.calls)
    }

    @Test
    fun keepsProcessingAfterFailureWithoutCommittingPastIt() {
        val attempt = Attempt()
        attempt.objects = 3
        attempt.inspectAt = { if (it == 0) Inspection.Unavailable else Inspection.Retired }
        assertEquals(Outcome.RETRY, attempt.consume())
        assertEquals(listOf("open 1", "inspect 0", "inspect 1", "inspect 2"), attempt.calls)
    }

    @Test
    fun startsANewAttemptForEverySiblingEvenAfterAnUncertainSend() {
        val attempt = Attempt()
        attempt.objects = 2
        attempt.inspectAt = {
            attempt.acknowledge = it == 1
            Inspection.Found(publication().tenant)
        }
        assertEquals(Outcome.RETRY, attempt.consume())
        assertEquals(
            publish + listOf("next", "send", "inspect 1") + publish.drop(2) + listOf("next", "send", "PUBLISHED"),
            attempt.calls,
        )
    }

    @Test
    fun validatesTheReadBeforeRetrieval() {
        val attempt = Attempt()
        attempt.answer = { Decision.Granted(publication(tenant = "bob")) }
        assertEquals(Outcome.INVALID_RESULT, attempt.consume())
        assertEquals(read, attempt.calls)
        for (route in listOf(null, publication(revision = "retired"))) {
            val changed = Attempt()
            changed.resolved = route
            assertEquals(if (route == null) Outcome.RETRY else Outcome.INVALID_RESULT, changed.consume())
            assertEquals(read + "resolve", changed.calls)
        }
    }

    @Test
    fun failsClosedAtEveryPermitBoundary() {
        for (phase in Phase.entries) {
            val changed = Decision.Granted(publication(source = "other"))
            for (decision in listOf(Decision.Denied, Decision.Unavailable, changed)) {
                val attempt = Attempt()
                attempt.answer = { if (it == phase) decision else Decision.Granted(publication()) }
                if (phase == Phase.REJECTED) attempt.prepared = Preparation.Invalid
                val expected =
                    when (phase) {
                        Phase.READ -> if (decision is Decision.Granted) read + "resolve" else read
                        Phase.PUBLISH -> publish
                        Phase.PUBLISHED -> publish + listOf("next", "send", "PUBLISHED")
                        Phase.REJECTED -> prepare + "REJECTED"
                    }
                val outcome =
                    when (decision) {
                        Decision.Denied -> Outcome.SETTLED
                        Decision.Unavailable -> Outcome.RETRY
                        is Decision.Granted -> Outcome.INVALID_RESULT
                    }
                assertEquals(outcome, attempt.consume())
                assertEquals(expected, attempt.calls)
            }
        }
        val invalid = Attempt()
        invalid.prepared = Preparation.Invalid
        assertEquals(Outcome.SETTLED, invalid.consume())
        assertEquals(prepare + "REJECTED", invalid.calls)
    }

    @Test
    fun unavailableOrInconsistentPreparationNeverPublishes() {
        for (result in listOf(Preparation.Unavailable, Preparation.Ready(0), Preparation.Ready(50_001))) {
            val attempt = Attempt()
            attempt.prepared = result
            val expected = if (result == Preparation.Unavailable) Outcome.RETRY else Outcome.INVALID_RESULT
            assertEquals(expected, attempt.consume())
            assertEquals(prepare, attempt.calls)
        }
        for (delivery in listOf(null, frame(publication(revision = "different")))) {
            val attempt = Attempt()
            attempt.prepared = Preparation.Ready(50_000)
            attempt.delivery = delivery
            assertEquals(if (delivery == null) Outcome.RETRY else Outcome.INVALID_RESULT, attempt.consume())
            assertEquals(publish + "next", attempt.calls)
        }
    }

    @Test
    fun replayAfterLostAcknowledgmentRequiresNewGrants() {
        val attempt = Attempt()
        attempt.acknowledge = false
        assertEquals(Outcome.RETRY, attempt.consume())
        assertEquals(publish + listOf("next", "send"), attempt.calls)
        attempt.acknowledge = true
        assertEquals(Outcome.SETTLED, attempt.consume())
        assertEquals(publish + listOf("next", "send") + publish + listOf("next", "send", "PUBLISHED"), attempt.calls)
    }

    @Test
    fun renewsAtOneSecondFromTheResponseEvenAcrossClockWraparound() {
        for (delay in listOf(999_999_999L, 1_000_000_000L, 1_000_000_001L)) {
            val attempt = Attempt()
            attempt.prepared = Preparation.Ready(2)
            attempt.latency = 2_000_000_000L
            attempt.now = Long.MAX_VALUE - 4_000_000_010L
            attempt.elapsed = delay
            assertEquals(Outcome.SETTLED, attempt.consume())
            assertEquals(if (delay < 1_000_000_000L) 1 else 2, attempt.calls.count { it == "PUBLISH" })
        }
    }

    @Test
    fun preservesOrdinalReservationsAfterTimeBasedRenewals() {
        val attempt = Attempt()
        val renewals = mutableListOf<Int>()
        attempt.elapsed = 100_000_000L
        attempt.prepared = Preparation.Ready(35)
        attempt.answer = {
            if (it == Phase.PUBLISH) renewals += attempt.sent
            Decision.Granted(publication())
        }
        assertEquals(Outcome.SETTLED, attempt.consume())
        assertEquals(listOf(0, 10, 20, 30, 32), renewals)
        assertEquals(35, attempt.sent)
    }

    @Test
    @OptIn(ExperimentalKotest::class)
    fun revocationLimitsEverySentPrefix() {
        val samples =
            runBlocking {
                val config = PropTestConfig(iterations = 128, seed = 12079L)
                checkAll(config, Arb.int(1..160), Arb.int(0..5)) { rows, grants ->
                    val attempt = Attempt()
                    attempt.prepared = Preparation.Ready(rows)
                    var left = grants
                    attempt.answer = {
                        if (it == Phase.PUBLISH && left-- == 0) Decision.Denied else Decision.Granted(publication())
                    }
                    assertEquals(Outcome.SETTLED, attempt.consume())
                    assertEquals(minOf(rows, 32 * grants), attempt.sent)
                    assertEquals(rows <= 32 * grants, "PUBLISHED" in attempt.calls)
                    assertEquals(minOf((rows + 31) / 32, grants + 1), attempt.calls.count { it == "PUBLISH" })
                }
            }
        assertEquals(128, samples.successes())
    }
}

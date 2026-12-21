package galadril.intake.adapter

import galadril.acquisition.Absent
import galadril.acquisition.Control
import galadril.acquisition.Job
import galadril.acquisition.Observation
import galadril.acquisition.Rejected
import galadril.acquisition.Routes
import galadril.intake.application.Capture
import galadril.intake.application.Cycle
import galadril.intake.application.Reconcile
import galadril.telemetry.ConnectorMeters
import io.micrometer.core.instrument.simple.SimpleMeterRegistry
import org.apache.camel.impl.DefaultCamelContext
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.io.IOException
import java.util.concurrent.CancellationException

private const val PREFIX = "galadril.intake."

private fun lease(
    id: String = "source",
    version: Long = 1,
    probe: Boolean = false,
    leased: Boolean = true,
): Job = Job(id, version, "account", "feed", "http", if (leased) "a".repeat(64) else "", probe, 16, "edge")

private class Gateway : Control {
    var jobs: List<Job>? = listOf(lease())
    var accepted = true
    var submissions = 0
    var last: Observation? = null
    var outcome = ""
    var reads = 0
    var read: () -> Observation = { Observation("b".repeat(64), byteArrayOf(1)) }

    override fun poll(): List<Job> = jobs ?: Result.failure<List<Job>>(IOException()).getOrThrow()

    override fun finish(
        job: Job,
        outcome: String,
        result: Observation?,
    ) {
        submissions += 1
        this.outcome = outcome
        last = result
        if (!accepted) Result.failure<Unit>(IOException()).getOrThrow()
    }
}

private class Worker(
    private val registry: SimpleMeterRegistry,
    val routes: Routes,
    val gateway: Gateway,
) {
    private val start = System.nanoTime()
    val port = AcquisitionAdapter(gateway, routes, ConnectorMeters(registry, false))
    private val service = Reconcile(port)

    fun poll(jobs: List<Job>?): Cycle {
        gateway.jobs = jobs
        return service.poll()
    }

    fun event(
        name: String,
        count: Int = 1,
        family: String = "edge",
    ) {
        val series =
            registry
                .get("${PREFIX}connector.events")
                .tag("${PREFIX}event", name)
                .tag("${PREFIX}family", family)
        assertEquals(count.toDouble(), series.counter().count())
    }

    fun noEvent(name: String) {
        val series = registry.find("${PREFIX}connector.events").tag("${PREFIX}event", name)
        assertNull(series.counter())
    }

    fun duration(outcome: String) {
        val series = registry.get("${PREFIX}connector.duration").tag("${PREFIX}outcome", outcome)
        assertEquals(1L, series.summary().count())
        val elapsed = series.summary().totalAmount()
        assertTrue(elapsed > 0 && elapsed <= (System.nanoTime() - start) / 1_000_000_000.0)
    }

    fun state(
        name: String,
        count: Int,
    ) {
        val series = registry.get("${PREFIX}connector.routes").tag("${PREFIX}state", name)
        assertEquals(count.toDouble(), series.gauge().value())
    }
}

private fun worker(test: Worker.() -> Unit) {
    val gateway = Gateway()
    DefaultCamelContext().use { context ->
        context.start()
        val reader =
            Routes(context) {
                gateway.reads += 1
                gateway.read()
            }
        reader.use {
            val meters = SimpleMeterRegistry()
            try {
                Worker(meters, reader, gateway).test()
            } finally {
                meters.close()
            }
        }
    }
}

internal class AcquisitionAdapterTest {
    @Test
    fun separatesProbesFromConfirmedDelivery() {
        worker {
            assertEquals(Cycle.ACQUIRED, poll(listOf(lease())))
            assertEquals(1, gateway.last?.size())
            state("active", 1)
            state("pending", 0)
            event("delivered")
            noEvent("probe")
            duration("success")
            assertEquals(Cycle.ACQUIRED, poll(listOf(lease(version = 2, probe = true))))
            assertNull(gateway.last)
            state("active", 0)
            event("delivered")
            event("probe")
            event("admitted", 2)
        }
    }

    @Test
    fun classifiesOutcomesAndRecoversAfterAnUnavailableSnapshot() {
        worker {
            assertEquals(Cycle.RETRY, poll(null))
            event("failed", family = "infrastructure")
            val idle = List(32) { lease("s$it", leased = false) }
            assertEquals(Cycle.IDLE, poll(idle))
            state("pending", 32)
            event("saturated", family = "infrastructure")
            event("reconnect", family = "infrastructure")
            gateway.read = { Result.failure<Observation>(Absent()).getOrThrow() }
            assertEquals(Cycle.IDLE, poll(listOf(lease())))
            assertEquals("absent", gateway.outcome)
            duration("absent")
            state("active", 1)
            gateway.read = { Result.failure<Observation>(Rejected()).getOrThrow() }
            assertEquals(Cycle.DENIED, poll(listOf(lease())))
            event("rejected")
            duration("rejected")
            gateway.read = { Result.failure<Observation>(IOException()).getOrThrow() }
            assertEquals(Cycle.RETRY, poll(listOf(lease())))
            event("failed")
            duration("retry")
            state("failed", 1)
            assertNull(gateway.last)
            assertEquals(Cycle.IDLE, poll(emptyList()))
            state("failed", 0)
        }
    }

    @Test
    fun retainsFailureOnlyForItsGenerationAndFencesUnconfirmedTeardown() {
        worker {
            gateway.accepted = false
            assertEquals(Cycle.RETRY, poll(listOf(lease())))
            state("failed", 1)
            assertEquals(Cycle.IDLE, poll(listOf(lease(leased = false))))
            state("failed", 1)
            state("pending", 0)
            assertEquals(Cycle.IDLE, poll(listOf(lease(version = 2, leased = false))))
            state("failed", 0)
            state("pending", 1)
            routes.close()
            assertFalse(port.remove("source"))
        }
    }

    @Test
    fun consumesTheExactAssignmentOnceEvenWhenConfirmationFails() {
        worker {
            val old = checkNotNull(port.poll()).single()
            val current = checkNotNull(port.poll()).single()
            assertEquals(Capture.ERROR, port.acquire(old))
            assertEquals(Capture.SUCCESS, port.acquire(current))
            gateway.accepted = false
            assertFalse(port.finish(current, Capture.SUCCESS))
            assertFalse(port.finish(current, Capture.SUCCESS))
            assertEquals(Capture.ERROR, port.acquire(current))
            assertEquals(1, gateway.submissions)
            assertEquals(1, gateway.reads)
            event("failed")
            noEvent("denied")
            noEvent("delivered")
            duration("retry")
        }
    }

    @Test
    fun refusesSettlementUnderAnIdenticallyNamedLeaseFromAnotherWorker() {
        worker {
            val foreign = checkNotNull(port.poll()).single()
            worker {
                val original = checkNotNull(port.poll()).single()
                assertEquals(Capture.SUCCESS, port.acquire(original))
                assertFalse(port.finish(foreign, Capture.SUCCESS))
                assertFalse(port.finish(original, Capture.SUCCESS))
                assertNull(gateway.last)
                assertEquals(0, gateway.submissions)
                noEvent("delivered")
            }
        }
    }

    @Test
    fun aRunningRouteCannotSatisfyTheNextGenerationBeforeRetirement() {
        worker {
            assertEquals(Cycle.ACQUIRED, poll(listOf(lease())))
            gateway.jobs = listOf(lease(version = 2, leased = false))
            val next = checkNotNull(port.poll()).single()
            state("active", 1)
            state("pending", 1)
            assertEquals(Capture.ERROR, port.acquire(next))
            assertTrue(port.remove(next.id))
            state("active", 0)
            state("pending", 1)
            assertEquals(1, gateway.reads)
        }
    }

    @Test
    fun discardsAnObservationOnAnInvalidSettlement() {
        worker {
            val current = checkNotNull(port.poll()).single()
            assertEquals(Capture.SUCCESS, port.acquire(current))
            assertFalse(port.finish(current, Capture.ABSENT))
            assertFalse(port.finish(current, Capture.SUCCESS))
            assertEquals(0, gateway.submissions)
        }
    }

    @Test
    fun reportsUnexpectedFailuresBeforeStoppingTheWorker() {
        worker {
            gateway.read = { Result.failure<Observation>(IllegalStateException()).getOrThrow() }
            val failure =
                assertThrows(IllegalStateException::class.java) {
                    assertEquals(Cycle.FAILED, poll(listOf(lease())))
                }
            assertNull(failure.cause)
            assertEquals(0, gateway.submissions)
            event("failed")
            state("failed", 1)
            duration("error")
        }
    }

    @Test
    fun anUnleasedProbeInvalidatesTheEntireSnapshot() {
        worker {
            assertEquals(Cycle.IDLE, poll(listOf(lease(leased = false))))
            state("pending", 1)
            assertEquals(Cycle.RETRY, poll(listOf(lease(probe = true, leased = false))))
            state("pending", 0)
            assertEquals(0, gateway.reads)
        }
    }

    @Test
    fun rejectsInvalidSnapshotsAndPropagatesCancellation() {
        worker {
            assertEquals(Cycle.IDLE, poll(listOf(lease(leased = false))))
            state("pending", 1)
            assertEquals(Cycle.DENIED, poll(listOf(lease(), lease())))
            state("pending", 0)
            assertEquals(0, gateway.reads)
            gateway.read = { Result.failure<Observation>(CancellationException()).getOrThrow() }
            val cancellation =
                assertThrows(CancellationException::class.java) {
                    assertEquals(Cycle.FAILED, poll(listOf(lease())))
                }
            assertNull(cancellation.message)
            assertEquals(0, gateway.submissions)
        }
    }
}

package galadril.intake

import galadril.acquisition.Control
import galadril.acquisition.Job
import galadril.acquisition.Observation
import galadril.acquisition.Routes
import galadril.intake.adapter.AcquisitionAdapter
import galadril.intake.application.Capture
import galadril.intake.application.Reconcile
import galadril.intake.application.SourcePort
import galadril.intake.composition.AcquisitionLoop
import galadril.intake.domain.Assignment
import galadril.telemetry.ConnectorMeters
import io.micrometer.core.instrument.simple.SimpleMeterRegistry
import org.apache.camel.impl.DefaultCamelContext
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.io.IOException

internal class AcquisitionLoopTest {
    @Test
    fun incompleteRetirementAndTerminalReadsFenceTheHost() {
        for (capture in listOf(Capture.SUCCESS, Capture.ERROR)) {
            val port =
                object : SourcePort {
                    var reads = 0

                    override fun poll(): List<Assignment> = listOfNotNull(Assignment.parse("one", 1, true, false))

                    override fun remove(id: String): Boolean = false

                    override fun acquire(job: Assignment): Capture {
                        reads += 1
                        return capture
                    }

                    override fun finish(
                        job: Assignment,
                        result: Capture,
                    ): Boolean = true
                }
            val delays = mutableListOf<Long>()
            val loop = AcquisitionLoop(Reconcile(port))
            var checks = 0
            assertEquals(1, loop.run({ checks++ == 0 }, { delays += it }))
            assertEquals(1, port.reads)
            assertEquals(if (capture == Capture.SUCCESS) listOf(100L) else emptyList<Long>(), delays)
        }
    }

    @Test
    fun serializesLeasesAndRetiresBeforeReturning() {
        val delays = mutableListOf<Long>()
        val results = mutableListOf<String>()
        val control =
            object : Control {
                override fun poll(): List<Job> {
                    assertTrue(results.size < 3)
                    if (delays.isEmpty()) return emptyList()
                    val lease = Job("air", 1, "service", "pilot", "http", "b".repeat(64), false, 16)
                    return listOf(lease)
                }

                override fun finish(
                    job: Job,
                    outcome: String,
                    result: Observation?,
                ) {
                    results += outcome
                }
            }
        DefaultCamelContext().use { context ->
            context.start()
            Routes(context) {
                if (delays.size == 1) Result.failure<Observation>(IOException()).getOrThrow()
                Observation("a".repeat(64), byteArrayOf(1))
            }.use { routes ->
                val meters = ConnectorMeters(SimpleMeterRegistry(), false)
                val loop = AcquisitionLoop(Reconcile(AcquisitionAdapter(control, routes, meters)))
                var checks = 0
                assertEquals(0, loop.run({ checks++ < 3 }, { delays += it }))
                assertNull(context.getRoute("galadril-slot-0"))
            }
        }
        assertEquals(listOf(1000L, 2000L, 100L), delays)
        assertEquals(listOf("retry", "success"), results)
    }
}

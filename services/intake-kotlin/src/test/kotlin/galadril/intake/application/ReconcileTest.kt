package galadril.intake.application

import galadril.intake.domain.Assignment
import io.kotest.common.ExperimentalKotest
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertSame
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

private fun source(
    id: String,
    version: Long = 1,
    leased: Boolean = true,
    probe: Boolean = false,
): Assignment = checkNotNull(Assignment.parse(id, version, leased, probe))

private class Worker : SourcePort {
    val calls = mutableListOf<String>()
    val reconciler = Reconcile(this)
    var desired: List<Assignment>? = emptyList()
    var blocked: String? = null
    var captured = Capture.SUCCESS
    var acknowledged = true

    fun cycle(vararg jobs: Assignment): Cycle {
        calls.clear()
        desired = jobs.toList()
        return reconciler.poll()
    }

    override fun poll(): List<Assignment>? = desired

    override fun remove(id: String): Boolean {
        calls += "remove $id"
        return blocked != id
    }

    override fun acquire(job: Assignment): Capture {
        assertSame(checkNotNull(desired).single { it.leased }, job)
        calls += "fetch ${job.id} ${job.version}"
        return captured
    }

    override fun finish(
        job: Assignment,
        result: Capture,
    ): Boolean {
        assertSame(checkNotNull(desired).single { it.leased }, job)
        calls += "finish ${job.id} $result"
        return acknowledged
    }
}

internal class ReconcileTest {
    @Test
    fun acceptsOnlyBoundedNamesAndPositiveGenerations() {
        for (invalid in listOf("", "A", "a.b", "a/b", "0a", "a\n", "é", "x".repeat(64))) {
            assertNull(Assignment.parse(invalid, 1, true, false))
        }
        assertNull(Assignment.parse("valid", 0, true, false))
        assertNull(Assignment.parse("valid", -1, true, false))
        assertNull(Assignment.parse("valid", 1, false, true))
        val lease = source("a_2-" + "x".repeat(59), Long.MAX_VALUE, probe = true)
        assertTrue(lease.leased)
        assertTrue(lease.probe)
        assertEquals(Long.MAX_VALUE, lease.version)
        assertEquals(63, lease.id.length)
    }

    @Test
    fun retiresRemovedAndChangedRoutesBeforeStartingNewWork() {
        val lane = Worker()
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        assertEquals(listOf("fetch a 1", "finish a SUCCESS"), lane.calls)
        assertEquals(Cycle.IDLE, lane.cycle(source("a", leased = false)))
        assertTrue(lane.calls.isEmpty())
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a", leased = false), source("b")))
        assertEquals(listOf("fetch b 1", "finish b SUCCESS"), lane.calls)
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("b", 2)))
        assertEquals(listOf("remove a", "remove b", "fetch b 2", "finish b SUCCESS"), lane.calls)
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("b", 2)))
        assertEquals(listOf("fetch b 2", "finish b SUCCESS"), lane.calls)
        assertEquals(Cycle.IDLE, lane.cycle(source("b", 3, leased = false)))
        assertEquals(listOf("remove b"), lane.calls)
        assertEquals(Cycle.IDLE, lane.cycle())
        assertTrue(lane.calls.isEmpty())
    }

    @Test
    fun validatesTheWholeSnapshotBeforeDispatch() {
        val invalid =
            listOf(
                listOf(source("a"), source("b")),
                listOf(source("a"), source("a", 3, leased = false)),
                listOf(source("prior", 4)),
                List(33) { source("item$it", leased = it == 0) },
            )
        for (jobs in invalid) {
            val lane = Worker()
            assertEquals(Cycle.ACQUIRED, lane.cycle(source("prior", 5)))
            assertEquals(Cycle.DENIED, lane.cycle(*jobs.toTypedArray()))
            assertEquals(listOf("remove prior"), lane.calls)
            assertTrue(lane.reconciler.stop())
            assertEquals(listOf("remove prior"), lane.calls)
        }
    }

    @Test
    fun keepsTheGenerationFenceAcrossPollLossWithoutRetainingAnyRoute() {
        val lane = Worker()
        assertEquals(Cycle.IDLE, lane.cycle(source("known", 5, leased = false)))
        lane.desired = null
        assertEquals(Cycle.RETRY, lane.reconciler.poll())
        assertEquals(Cycle.DENIED, lane.cycle(source("known", 4)))
        assertTrue(lane.calls.isEmpty())
        assertEquals(Cycle.DENIED, lane.cycle(source("known", 4)))
        assertTrue(lane.calls.isEmpty())
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("known", 5)))
        assertEquals(listOf("fetch known 5", "finish known SUCCESS"), lane.calls)
    }

    @Test
    fun tearsDownOneShotProbesAndNeverPersistsThem() {
        val lane = Worker()
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a", 2, probe = true)))
        assertEquals(listOf("remove a", "fetch a 2", "finish a SUCCESS", "remove a"), lane.calls)
        assertEquals(Cycle.IDLE, lane.cycle())
        assertTrue(lane.calls.isEmpty())
    }

    @Test
    fun neverReusesAnUnconfirmedRouteEvenIfTheNextPollRestoresItsGeneration() {
        val lane = Worker()
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        lane.blocked = "a"
        assertEquals(Cycle.FAILED, lane.cycle(source("a", 2)))
        assertEquals(Cycle.FAILED, lane.cycle(source("a")))
        assertEquals(listOf("remove a"), lane.calls)
        lane.blocked = null
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a", 2)))
        assertEquals(listOf("remove a", "fetch a 2", "finish a SUCCESS"), lane.calls)
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a", 2, probe = true)))
        assertEquals(listOf("remove a", "fetch a 2", "finish a SUCCESS", "remove a"), lane.calls)
    }

    @Test
    fun explicitStopFailureFencesFurtherReadsUntilTheRouteIsRemoved() {
        val lane = Worker()
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        lane.blocked = "a"
        assertFalse(lane.reconciler.stop())
        assertEquals(Cycle.FAILED, lane.cycle(source("a")))
        assertEquals(listOf("remove a"), lane.calls)
        lane.blocked = null
        assertTrue(lane.reconciler.stop())
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        assertEquals(listOf("fetch a 1", "finish a SUCCESS"), lane.calls)
    }

    @Test
    fun retiresEverythingOnPollLossAndRetriesOutstandingRemovals() {
        val lane = Worker()
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a")))
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("a", leased = false), source("b")))
        lane.desired = null
        lane.calls.clear()
        lane.blocked = "a"
        assertEquals(Cycle.FAILED, lane.reconciler.poll())
        assertEquals(listOf("remove a", "remove b"), lane.calls)
        assertFalse(lane.reconciler.stop())
        assertEquals(Cycle.FAILED, lane.cycle(source("c")))
        assertEquals(listOf("remove a"), lane.calls)
        lane.blocked = null
        lane.desired = null
        lane.calls.clear()
        assertEquals(Cycle.RETRY, lane.reconciler.poll())
        assertEquals(listOf("remove a"), lane.calls)
        assertTrue(lane.reconciler.stop())
        assertEquals(Cycle.ACQUIRED, lane.cycle(source("c")))
        assertEquals(listOf("fetch c 1", "finish c SUCCESS"), lane.calls)
    }

    @Test
    fun reportsEveryReadOnceAndRetiresFailedRoutes() {
        val cases =
            mapOf(
                Capture.SUCCESS to Cycle.ACQUIRED,
                Capture.ABSENT to Cycle.IDLE,
                Capture.ERROR to Cycle.FAILED,
                Capture.RETRY to Cycle.RETRY,
                Capture.REJECTED to Cycle.DENIED,
            )
        val lane = Worker()
        for ((captured, cycle) in cases) {
            lane.captured = captured
            assertEquals(cycle, lane.cycle(source("a")))
            val expected = listOf("fetch a 1", "finish a $captured")
            val keep = captured == Capture.SUCCESS || captured == Capture.ABSENT
            assertEquals(if (keep) expected else expected + "remove a", lane.calls)
        }
        lane.acknowledged = false
        lane.captured = Capture.SUCCESS
        assertEquals(Cycle.RETRY, lane.cycle(source("a")))
        assertEquals(listOf("fetch a 1", "finish a SUCCESS", "remove a"), lane.calls)
        lane.blocked = "a"
        assertEquals(Cycle.FAILED, lane.cycle(source("a", probe = true)))
        assertFalse(lane.reconciler.stop())
    }

    @Test
    @OptIn(ExperimentalKotest::class)
    fun onlyTheLeasedSourceRunsRegardlessOfSnapshotOrder() {
        val samples =
            runBlocking {
                val config = PropTestConfig(iterations = 128, seed = 89431L)
                checkAll(config, Arb.int(1..32), Arb.int(0..31)) { size, index ->
                    val lane = Worker()
                    lane.desired = List(size) { source("entry$it", leased = it == index) }
                    if (index < size) {
                        assertEquals(Cycle.ACQUIRED, lane.reconciler.poll())
                        assertEquals(listOf("fetch entry$index 1", "finish entry$index SUCCESS"), lane.calls)
                    } else {
                        assertEquals(Cycle.IDLE, lane.reconciler.poll())
                        assertTrue(lane.calls.isEmpty())
                    }
                }
            }
        assertEquals(128, samples.successes())
    }
}

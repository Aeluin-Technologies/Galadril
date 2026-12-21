package galadril.intake

import galadril.bindings.Channel
import galadril.bindings.Reply
import galadril.intake.adapter.NativeAcquisition
import galadril.intake.application.Decision
import galadril.intake.application.Inspection
import galadril.intake.application.Phase
import galadril.intake.application.Preparation
import org.junit.jupiter.api.Assertions.assertArrayEquals
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

internal class NativeAcquisitionTest {
    internal class Binding : Channel {
        var tenant = "tenant"
        var status = Channel.OK
        var notifications = "s3-notification"
        var brokers = "redpanda:9092"
        var group = "galadril-pipeline"
        var topic: String? = "raw"
        var nullRecord = false
        val calls = mutableListOf<Int>()
        var payload = byteArrayOf()
        var parent = ""

        override fun exchange(
            opcode: Int,
            bytes: ByteArray,
        ): Reply {
            calls += opcode
            payload = bytes
            return Reply(
                status,
                12,
                tenant,
                "pipeline",
                "r42",
                "source",
                topic,
                OBSERVATION_ID,
                byteArrayOf(0, 0, 0, 0, 1, 0),
                if (nullRecord) null else ByteArray(32),
                brokers,
                group,
                notifications,
                "parent",
                "state",
            )
        }

        override fun parent(
            traceparent: String,
            tracestate: String,
        ) {
            parent = "$traceparent/$tracestate"
        }

        override fun close() {
            calls += -1
        }
    }

    @Test
    fun rejectsUntrustedConnectorCombinations() {
        val link = Binding()
        link.status = Channel.UNAVAILABLE
        assertNull(NativeAcquisition.connect(link))
        link.status = Channel.OK
        link.group = "other"
        assertNull(NativeAcquisition.connect(link))
        link.group = "galadril-e2e"
        assertNotNull(NativeAcquisition.connect(link))
        link.notifications = "s3-notification?override"
        assertNull(NativeAcquisition.connect(link))
        link.notifications = "s3-notification"
        link.brokers += ",localhost:9092"
        assertNull(NativeAcquisition.connect(link))
    }

    @Test
    fun scopesEachCommandAndTransfersTheExactBytes() {
        val link = Binding()
        val session = checkNotNull(NativeAcquisition.connect(link))
        assertEquals(listOf(Channel.CONFIG), link.calls)
        assertEquals(link.brokers, session.subscription.brokers)
        assertEquals(link.group, session.subscription.group)
        assertEquals(link.notifications, session.subscription.notifications)
        session.parent("upstream", "foreign")
        assertEquals("upstream/foreign", link.parent)
        assertEquals(12, session.open(byteArrayOf(3, 5)))
        assertArrayEquals(byteArrayOf(3, 5), link.payload)
        val head = session.inspect(258)
        assertTrue(head is Inspection.Found && head.tenant.value == "tenant")
        assertArrayEquals(byteArrayOf(0, 0, 1, 2), link.payload)
        val grant = session.permit(Phase.READ)
        val route = checkNotNull(session.resolve())
        assertTrue(grant is Decision.Granted && grant.publication.sameRoute(route))
        assertEquals("pipeline", route.pipeline)
        assertEquals("r42", route.revision.value)
        assertEquals("source", route.source.value)
        assertEquals("tenant", route.tenant.value)
        val ready = session.prepare()
        assertTrue(ready is Preparation.Ready && ready.count == 12)
        assertTrue(session.permit(Phase.PUBLISH) is Decision.Granted)
        val frame = checkNotNull(session.next())
        assertTrue(route.sameRoute(frame.publication))
        assertEquals("raw", frame.topic)
        assertEquals(OBSERVATION_ID, frame.key.value)
        assertArrayEquals(byteArrayOf(0, 0, 0, 0, 1, 0), frame.value)
        assertArrayEquals(ByteArray(32), frame.mac)
        assertEquals("parent", session.traceparent)
        assertEquals("state", session.tracestate)
        assertTrue(session.permit(Phase.PUBLISHED) is Decision.Granted)
        assertTrue(session.permit(Phase.REJECTED) is Decision.Granted)
        assertEquals(listOf(1, 2, 3, 4, 8, 9, 5, 10, 7, 6), link.calls)
        session.finish(true)
        session.finish(false)
        assertEquals(listOf(13, 14), link.calls.takeLast(2))
    }

    @Test
    fun missingProjectionNeverReusesThePreviousPublication() {
        val binding = Binding()
        var lost = false
        val channel =
            object : Channel by binding {
                override fun exchange(
                    opcode: Int,
                    bytes: ByteArray,
                ): Reply? = if (lost) null else binding.exchange(opcode, bytes)
            }
        val source = checkNotNull(NativeAcquisition.connect(channel))
        assertNotNull(source.resolve())
        assertNotNull(source.next())
        lost = true
        assertNull(source.resolve())
        assertNull(source.next())
    }

    @Test
    fun failsClosedOnInvalidProjectionsAndUncertainOutcomes() {
        val link = Binding()
        val session = checkNotNull(NativeAcquisition.connect(link))
        link.status = Channel.ABSENT
        assertEquals(Inspection.Retired, session.inspect(0))
        assertEquals(Decision.Denied, session.permit(Phase.READ))
        link.status = Channel.INVALID
        assertEquals(Preparation.Invalid, session.prepare())
        link.status = Channel.UNAVAILABLE
        assertEquals(Preparation.Unavailable, session.prepare())
        assertNull(session.open(byteArrayOf(42)))
        for (code in listOf(Channel.UNAVAILABLE, Channel.OK)) {
            link.status = code
            if (code == Channel.OK) link.tenant = ""
            assertEquals(Inspection.Unavailable, session.inspect(0))
            assertEquals(Decision.Unavailable, session.permit(Phase.PUBLISH))
            assertNull(session.resolve())
            assertNull(session.next())
        }
        link.tenant = "tenant"
        link.nullRecord = true
        assertNull(session.next())
        link.nullRecord = false
        link.topic = null
        assertNull(session.next())
        link.topic = "bad#topic"
        assertNull(session.next())
    }
}

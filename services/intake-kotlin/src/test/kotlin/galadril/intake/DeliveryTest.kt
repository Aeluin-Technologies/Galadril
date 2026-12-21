package galadril.intake

import galadril.intake.domain.Delivery
import galadril.intake.domain.Observation
import galadril.intake.domain.Publication
import galadril.intake.domain.Tenant
import io.kotest.common.ExperimentalKotest
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertSame
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

internal const val OBSERVATION_ID = "b9e91b50-ac3d-5ac9-89fb-a1549ad39103"

internal fun publication(
    tenant: String = "alice",
    pipeline: String = "Pipeline_2",
    revision: String = "r-007",
    source: String = "temperature.é",
): Publication = checkNotNull(Publication.parse(tenant, pipeline, revision, source))

internal fun frame(
    pin: Publication = publication(),
    topic: String = "sensor.raw-2",
    key: String = OBSERVATION_ID,
    value: ByteArray = byteArrayOf(0, 0, 0, 0, 1, 0),
    mac: ByteArray = ByteArray(32),
): Delivery? = Delivery.parse(pin, topic, key, value, mac)

internal class DeliveryTest {
    @Test
    fun requiresExactPublicationCoordinates() {
        val pin = publication()
        assertTrue(pin.sameRoute(publication()))
        assertFalse(pin.sameRoute(publication(tenant = "Alice")))
        assertFalse(pin.sameRoute(publication(pipeline = "pipeline_2")))
        assertFalse(pin.sameRoute(publication(revision = "r-008")))
        assertFalse(pin.sameRoute(publication(source = "temperature.e")))
        assertEquals("alice", pin.tenant.value)
        assertEquals("Pipeline_2", pin.pipeline)
        assertEquals("r-007", pin.revision.value)
        assertEquals("temperature.é", pin.source.value)
        for (invalid in listOf("", "t.a", "x:y", "a/b", "t ", "漢", "a\n", "a".repeat(129))) {
            assertNull(Publication.parse(invalid, "p", "r", "s"))
            assertNull(Publication.parse("t", invalid, "r", "s"))
            assertNull(Publication.parse("t", "p", invalid, "s"))
        }
        for (invalid in listOf("", " ", " a", "a ", "a\tb", "a\u0000", "\ud800", "é".repeat(129), "a".repeat(256))) {
            assertNull(Publication.parse("t", "p", "r", invalid))
        }
        for (valid in listOf("soil α", "a".repeat(255), "é".repeat(128), "🍁".repeat(64))) {
            assertEquals(valid, publication(source = valid).source.value)
        }
    }

    @Test
    @OptIn(ExperimentalKotest::class)
    fun boundsIdentitySegmentsIndependently() {
        val samples =
            runBlocking {
                checkAll(PropTestConfig(iterations = 256, seed = 20261221L), Arb.int(0..150)) { size ->
                    val id = "A".repeat(size)
                    assertEquals(size in 1..64, Tenant.parse(id) != null)
                    assertEquals(size in 1..128, Publication.parse("t", id, id, "s") != null)
                }
            }
        assertEquals(256, samples.successes())
    }

    @Test
    fun rejectsNonCanonicalObservationKeys() {
        assertEquals(OBSERVATION_ID, Observation.parse(OBSERVATION_ID)?.value)
        val malformed =
            listOf(
                "",
                OBSERVATION_ID.uppercase(),
                OBSERVATION_ID.drop(1),
                OBSERVATION_ID.replace("-5", "-4"),
                OBSERVATION_ID.replace("-89", "-c9"),
            )
        for (invalid in malformed) {
            assertNull(frame(key = invalid))
        }
    }

    @Test
    fun restrictsDestinationsToSourceTopics() {
        val reserved =
            listOf(
                "s3-notification",
                "pipeline.commands.cpu.v1",
                "pipeline.commands.future.v2",
                "pipeline.results.v1",
                "pipeline.lineage.v1",
                "pipeline.dead-letter.v1",
            )
        for (topic in reserved) {
            assertNull(frame(topic = topic))
        }
        for (topic in listOf("", ".", "..", "__consumer_offsets", "kafka:in", "raw?x", "a,b", "a/b", "a".repeat(250))) {
            assertNull(frame(topic = topic))
        }
        assertNotNull(frame(topic = "a".repeat(249)))
        assertNotNull(frame(topic = "a"))
    }

    @Test
    fun handsOffExactSignedBytes() {
        val pin = publication()
        val mac = ByteArray(32) { 7 }
        val value = byteArrayOf(0, 1, 2, 3, 4)
        val delivery = checkNotNull(frame(pin = pin, value = value, mac = mac))
        assertSame(pin, delivery.publication)
        assertSame(mac, delivery.mac)
        assertSame(value, delivery.value)
        assertEquals("sensor.raw-2", delivery.topic)
        assertEquals(OBSERVATION_ID, delivery.key.value)
        assertNotNull(frame(value = "{}".encodeToByteArray()))
        assertNotNull(frame(value = ByteArray(983_040)))
        assertNull(frame(value = ByteArray(983_041)))
        assertNull(frame(value = byteArrayOf()))
        assertNull(frame(value = ByteArray(4)))
        assertNull(frame(value = byteArrayOf(1, 0, 0, 0, 0)))
        assertNull(frame(value = "{".encodeToByteArray()))
        assertNull(frame(value = "{x".encodeToByteArray()))
        assertNull(frame(mac = ByteArray(31)))
        assertNull(frame(mac = ByteArray(33)))
    }
}

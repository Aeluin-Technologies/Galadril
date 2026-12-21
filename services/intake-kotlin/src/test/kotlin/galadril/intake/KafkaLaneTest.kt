package galadril.intake

import galadril.intake.adapter.KafkaLane
import galadril.intake.adapter.MonotonicClock
import galadril.intake.adapter.Subscription
import galadril.intake.adapter.TracedAcquisition
import galadril.intake.application.Decision
import galadril.intake.application.Inspection
import galadril.intake.application.Phase
import galadril.intake.application.Preparation
import galadril.intake.domain.Delivery
import galadril.intake.domain.Publication
import org.apache.camel.Consumer
import org.apache.camel.Exchange
import org.apache.camel.Processor
import org.apache.camel.Producer
import org.apache.camel.component.kafka.KafkaComponent
import org.apache.camel.component.kafka.KafkaConstants
import org.apache.camel.component.kafka.KafkaEndpoint
import org.apache.camel.component.kafka.KafkaProducer
import org.apache.camel.component.kafka.consumer.DefaultKafkaManualCommitFactory
import org.apache.camel.component.kafka.consumer.KafkaManualCommit
import org.apache.camel.impl.DefaultCamelContext
import org.apache.camel.support.DefaultConsumer
import org.apache.camel.support.DefaultExchange
import org.apache.camel.support.DefaultProducer
import org.apache.kafka.clients.producer.ProducerRecord
import org.apache.kafka.common.header.internals.RecordHeaders
import org.apache.kafka.common.serialization.ByteArrayDeserializer
import org.apache.kafka.common.serialization.ByteArraySerializer
import org.junit.jupiter.api.Assertions.assertArrayEquals
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertSame
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException

private const val OBSERVATION = "4bc0a7f1-5d03-5ed1-adb3-4ee2cd7fbb9f"
private const val BROKER = "redpanda:9092"
private val subscription = checkNotNull(Subscription.parse(BROKER, "galadril-e2e", "s3-notification"))
private const val INPUT = "kafka:bronze-ingress"
private const val OUTPUT = "kafka:bronze-output"

internal class KafkaLaneTest {
    private class Encoder(
        endpoint: KafkaEndpoint,
    ) : KafkaProducer(endpoint) {
        fun encode(frame: Exchange): ProducerRecord<*, *> = createRecord(frame, frame.message)
    }

    internal class Fixture(
        val context: DefaultCamelContext,
    ) : TracedAcquisition {
        var incoming = "" to ""
        val completions = mutableListOf<Boolean>()
        override var traceparent = ""
        override var tracestate = ""

        override fun parent(
            traceparent: String,
            tracestate: String,
        ) {
            incoming = traceparent to tracestate
        }

        override fun finish(settled: Boolean) {
            completions += settled
        }

        val events = mutableListOf<String>()
        val frames = mutableListOf<Exchange>()
        val pin = checkNotNull(Publication.parse("acme", "pipeline", "revision", "source"))
        val tag = ByteArray(32) { -1 }
        var body = byteArrayOf(0, 0, 0, 0, 1, -128)
        var recordCount: Int? = 1
        var sendFailure = false
        var refused = false
        lateinit var receiver: Processor
        val component = KafkaComponent(context)
        val input =
            object : KafkaEndpoint(INPUT, component) {
                override fun createConsumer(processor: Processor): Consumer {
                    receiver = processor
                    return object : DefaultConsumer(this, processor) {
                        override fun doStart() {
                            events += "listen"
                        }

                        override fun doStop() {
                            events += "stop"
                        }
                    }
                }
            }
        val output =
            object : KafkaEndpoint(OUTPUT, component) {
                override fun createProducer(): Producer =
                    object : DefaultProducer(this) {
                        override fun doStart() {
                            events += "connect"
                        }

                        override fun doStop() {
                            events += "close"
                        }

                        override fun process(exchange: Exchange) {
                            events += "send"
                            frames += exchange
                            if (sendFailure) {
                                return CompletableFuture.failedFuture<Unit>(IllegalStateException()).get()
                            }
                            if (refused) exchange.setException(IllegalStateException())
                        }
                    }
            }

        fun receive(
            payload: ByteArray? = byteArrayOf(7),
            commit: KafkaManualCommit? = KafkaManualCommit { events += "commit" },
            malformed: Boolean = false,
            headers: RecordHeaders? = null,
        ): Exchange {
            val exchange = DefaultExchange(context)
            val message = exchange.message
            message.setHeader("ce_id", "forged")
            message.setHeader("traceparent", "forged")
            message.setHeader(KafkaConstants.HEADERS, headers)
            message.setHeader("galadril-tenant-id", "forged")
            message.setHeader(KafkaConstants.OVERRIDE_TOPIC, "foreign")
            message.setHeader(KafkaConstants.MANUAL_COMMIT, commit)
            message.body = payload
            if (malformed) message.body = "untyped"
            receiver.process(exchange)
            return exchange
        }

        override fun open(payload: ByteArray): Int? {
            assertArrayEquals(byteArrayOf(7), payload)
            events += "acquire"
            return recordCount
        }

        override fun inspect(index: Int): Inspection = Inspection.Found(pin.tenant)

        override fun permit(phase: Phase): Decision {
            events += phase.name
            return Decision.Granted(pin)
        }

        override fun resolve(): Publication = pin

        override fun prepare(): Preparation = Preparation.Ready(1)

        override fun next(): Delivery? = Delivery.parse(pin, "raw", OBSERVATION, body, tag)
    }

    private fun exercise(block: Fixture.() -> Unit) {
        DefaultCamelContext().use { context ->
            val fixture = Fixture(context)
            fixture.input.kafkaManualCommitFactory = DefaultKafkaManualCommitFactory()
            assertNull(context.addEndpoint(INPUT, fixture.input))
            assertNull(context.addEndpoint(OUTPUT, fixture.output))
            context.start()
            val lane = KafkaLane.open(context, fixture, subscription) { fixture.events += "halt" }
            checkNotNull(lane).use {
                it.start()
                assertEquals(listOf("connect", "listen"), fixture.events)
                fixture.events.clear()
                fixture.block()
            }
            assertEquals(listOf("stop", "close"), fixture.events.takeLast(2))
        }
    }

    @Test
    fun samplesTheSystemMonotonicClock() {
        val before = System.nanoTime()
        val sample = MonotonicClock.nanos()
        assertTrue(sample - before >= 0L)
        assertTrue(System.nanoTime() - sample >= 0L)
    }

    @Test
    fun missingTransportPreventsStartup() {
        for (missing in listOf(INPUT, OUTPUT)) {
            DefaultCamelContext().use { context ->
                val fixture = Fixture(context)
                val broken =
                    object : KafkaEndpoint(missing, fixture.component) {
                        override fun createProducer(): Producer? = null

                        override fun createConsumer(processor: Processor): Consumer? = null
                    }
                assertNull(context.addEndpoint(INPUT, if (missing == INPUT) broken else fixture.input))
                assertNull(context.addEndpoint(OUTPUT, if (missing == OUTPUT) broken else fixture.output))
                context.start()
                assertNull(KafkaLane.open(context, fixture, subscription) { fixture.events += "halt" })
                assertTrue(fixture.events.isEmpty())
            }
        }
    }

    @Test
    fun readsOnlyBoundedRawTraceFieldsAndPublishesTheSessionContext() {
        exercise {
            val parent = "00-0123456789abcdef0123456789abcdef-1234567890abcdef-01"
            val headers = RecordHeaders()
            assertSame(headers, headers.add("TraceParent", parent.encodeToByteArray()))
            assertSame(headers, headers.add("traceparent", "ignored".encodeToByteArray()))
            assertSame(headers, headers.add("tracestate", ByteArray(512) { 97 }))
            traceparent = parent.replace("abcdef-01", "abcde0-01")
            tracestate = "vendor=out"
            assertNull(receive(headers = headers).exception)
            assertEquals(parent to "a".repeat(512), incoming)
            val sent = frames.single().message
            assertArrayEquals(traceparent.encodeToByteArray(), sent.getHeader("traceparent", ByteArray::class.java))
            assertArrayEquals(tracestate.encodeToByteArray(), sent.getHeader("tracestate", ByteArray::class.java))

            assertNull(receive().exception)
            assertEquals("" to "", incoming)
            traceparent = ""
            val malformed = RecordHeaders()
            assertSame(malformed, malformed.add("traceparent", null))
            assertSame(malformed, malformed.add("tracestate", ByteArray(513) { 97 }))
            assertNull(receive(headers = malformed).exception)
            assertEquals("" to "", incoming)
            assertNull(frames.last().message.getHeader("traceparent"))
            assertNull(frames.last().message.getHeader("tracestate"))

            val control = RecordHeaders()
            assertSame(control, control.add("traceparent", byteArrayOf(10)))
            assertNull(receive(headers = control).exception)
            assertEquals("" to "", incoming)
            traceparent = parent
            tracestate = ""
            assertNull(receive(headers = RecordHeaders()).exception)
            assertEquals("" to "", incoming)
            assertNull(frames.last().message.getHeader("tracestate"))
        }
    }

    @Test
    fun configuresManualSynchronousBinaryDelivery() {
        exercise {
            val incoming = input.configuration
            assertEquals(BROKER, incoming.brokers)
            assertEquals("galadril-e2e", incoming.groupId)
            assertEquals("s3-notification", incoming.topic)
            assertEquals("earliest", incoming.autoOffsetReset)
            assertFalse(incoming.isAutoCommitEnable)
            assertTrue(incoming.isAllowManualCommit)
            assertNull(input.kafkaManualCommitFactory)
            assertTrue(incoming.isBreakOnFirstError)
            assertEquals(1, incoming.maxPollRecords)
            assertEquals(3_600_000, incoming.maxPollIntervalMs)
            assertEquals("false", incoming.additionalProperties["allow.auto.create.topics"])
            assertEquals(1, incoming.consumersCount)
            assertEquals(ByteArrayDeserializer::class.java.name, incoming.valueDeserializer)
            assertEquals(ByteArrayDeserializer::class.java.name, incoming.keyDeserializer)
            val filter = incoming.headerFilterStrategy
            assertTrue(filter.applyFilterToExternalHeaders("origin", "spoof", DefaultExchange(context)))
            val outgoing = output.configuration
            assertEquals(BROKER, outgoing.brokers)
            assertFalse(outgoing.isUseIterator)
            assertEquals("all", outgoing.getRequestRequiredAcks())
            assertEquals(ByteArraySerializer::class.java.name, outgoing.keySerializer)
            assertEquals(ByteArraySerializer::class.java.name, outgoing.valueSerializer)
            assertEquals(5000, outgoing.maxBlockMs)
            assertEquals(4000, outgoing.getRequestTimeoutMs())
            assertEquals(5000, outgoing.deliveryTimeoutMs)
        }
    }

    @Test
    fun onlyCommitsAfterTheJournalAndBrokerAgree() {
        exercise {
            assertNull(receive().exception)
            assertEquals(listOf("acquire", "READ", "PUBLISH", "send", "PUBLISHED", "commit"), events)
            assertEquals(listOf(true), completions)
            val message = frames.single().message
            assertArrayEquals(body, message.getBody(ByteArray::class.java))
            assertArrayEquals(tag, message.getHeader("galadril-ingestion-mac", ByteArray::class.java))
            assertEquals("raw", message.getHeader(KafkaConstants.OVERRIDE_TOPIC))
            val expected =
                mapOf(
                    KafkaConstants.KEY to OBSERVATION,
                    "galadril-tenant-id" to "acme",
                    "galadril-pipeline-id" to "pipeline",
                    "galadril-pipeline-revision" to "revision",
                    "ce_specversion" to "1.0",
                    "ce_id" to OBSERVATION,
                    "ce_type" to "io.galadril.ingestion.observation.v1",
                    "ce_source" to "urn:galadril:intake",
                    "content-type" to "application/avro",
                )
            val present = expected.keys + setOf(KafkaConstants.OVERRIDE_TOPIC, "galadril-ingestion-mac")
            assertEquals(present, message.headers.keys)
            for ((key, value) in expected) {
                assertArrayEquals(value.encodeToByteArray(), message.getHeader(key, ByteArray::class.java))
            }
            val binary = Encoder(output).encode(frames.single())
            assertEquals("raw", binary.topic())
            assertSame(body, binary.value())
            assertSame(message.getHeader(KafkaConstants.KEY), binary.key())
            val headers = binary.headers().map { it.key() }.sorted()
            assertEquals((expected.keys - KafkaConstants.KEY + "galadril-ingestion-mac").sorted(), headers)
            for (name in headers) {
                val value = binary.headers().lastHeader(name).value()
                assertArrayEquals(message.getHeader(name, ByteArray::class.java), value)
            }
            body = "{}".encodeToByteArray()
            assertNull(receive().exception)
            assertArrayEquals(
                "application/json".encodeToByteArray(),
                frames.last().message.getHeader("content-type", ByteArray::class.java),
            )
        }
    }

    @Test
    fun fencesLaterOffsetsAfterUncertainProcessing() {
        exercise {
            assertNull(receive(null).exception)
            recordCount = null
            assertNotNull(receive().exception)
            assertNotNull(receive(null).exception)
            assertEquals(listOf("commit", "acquire", "halt"), events)
            assertEquals(listOf(true, false), completions)
        }
    }

    @Test
    fun rejectsMissingCommitAndUntypedPayloadBeforeAdmission() {
        exercise {
            assertNotNull(receive(commit = null).exception)
            assertEquals(listOf("halt"), events)
        }
        exercise {
            assertNotNull(receive(malformed = true).exception)
            assertEquals(listOf("halt"), events)
        }
    }

    @Test
    fun fencesAfterCommitException() {
        exercise {
            val fault = IllegalStateException()
            val commit = KafkaManualCommit { assertNotNull(CompletableFuture.failedFuture<Unit>(fault).join()) }
            val failure =
                assertThrows(CompletionException::class.java) {
                    assertNull(receive(null, commit).exception)
                }
            assertSame(fault, failure.cause)
            assertEquals(listOf(false), completions)
            assertNotNull(receive().exception)
            assertEquals(listOf("halt"), events)
        }
    }

    @Test
    fun failedDeliveriesPreventGatewayCompletionAndCommit() {
        for (exception in listOf(false, true)) {
            exercise {
                sendFailure = exception
                refused = !exception
                assertNotNull(receive().exception)
                assertEquals(listOf("acquire", "READ", "PUBLISH", "send", "halt"), events)
            }
        }
    }
}

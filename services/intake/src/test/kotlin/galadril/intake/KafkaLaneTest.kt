package galadril.intake

import galadril.bindings.Channel
import galadril.bindings.Reply
import galadril.intake.adapter.KafkaLane
import galadril.intake.adapter.MonotonicClock
import galadril.intake.adapter.NativeAcquisition
import galadril.intake.adapter.Subscription
import galadril.intake.adapter.TracedAcquisition
import galadril.intake.adapter.settlementFailure
import galadril.intake.application.Decision
import galadril.intake.application.Inspection
import galadril.intake.application.Outcome
import galadril.intake.application.Phase
import galadril.intake.application.Preparation
import galadril.intake.domain.Delivery
import galadril.intake.domain.Publication
import galadril.telemetry.CamelTrace
import galadril.telemetry.IntakeMeters
import io.micrometer.core.instrument.simple.SimpleMeterRegistry
import io.opentelemetry.api.common.AttributeKey
import io.opentelemetry.api.trace.StatusCode
import io.opentelemetry.api.trace.propagation.W3CTraceContextPropagator
import io.opentelemetry.context.Context
import io.opentelemetry.context.propagation.ContextPropagators
import io.opentelemetry.sdk.trace.ReadWriteSpan
import io.opentelemetry.sdk.trace.ReadableSpan
import io.opentelemetry.sdk.trace.SdkTracerProvider
import io.opentelemetry.sdk.trace.SpanProcessor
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
import org.apache.camel.opentelemetry2.OpenTelemetryTracer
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
import java.nio.ByteBuffer
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException

private const val OBSERVATION = "4bc0a7f1-5d03-5ed1-adb3-4ee2cd7fbb9f"
private const val BROKER = "redpanda:9092"
private val subscription = checkNotNull(Subscription.parse(BROKER, "galadril-e2e", "s3-notification"))
private const val INPUT = "kafka:bronze-ingress"
private const val OUTPUT = "kafka:bronze-output"

/** Emulates the binding after storage admission. The transport must preserve each signed projection. */
private class MixedNotification : Channel {
    val calls = mutableListOf<Int>()
    val inspected = mutableListOf<Int>()
    val keys = listOf(OBSERVATION, OBSERVATION_ID, "a57cb7de-c06a-5678-be9c-d516647285ca")
    val tags = listOf(ByteArray(32) { 1 }, ByteArray(32) { 2 }, ByteArray(32) { 3 })
    val values =
        listOf(
            byteArrayOf(0, 0, 0, 0, 42, 2),
            byteArrayOf(0, 0, 0, 0, 42, 4),
            byteArrayOf(0, 0, 0, 0, 43, 6),
        )
    private var candidate = -1
    private var sent = 0

    override fun parent(
        traceparent: String,
        tracestate: String,
    ) = Unit

    override fun close() = Unit

    private fun status(opcode: Int): Int =
        when {
            candidate == 0 && opcode == Channel.READ -> Channel.ABSENT
            candidate == 1 && opcode == Channel.INSPECT -> Channel.ABSENT
            candidate == 3 && opcode == Channel.PREPARE -> Channel.INVALID
            else -> Channel.OK
        }

    override fun exchange(
        opcode: Int,
        bytes: ByteArray,
    ): Reply {
        calls += opcode
        if (opcode == Channel.INSPECT) {
            candidate = ByteBuffer.wrap(bytes).int
            inspected += candidate
        }
        val index = if (opcode == Channel.NEXT) sent++ else 0
        val tenant = if (candidate == 4) "beta" else "alpha"
        val count =
            when {
                opcode == Channel.OPEN -> 5
                candidate == 2 -> 2
                else -> 1
            }
        return Reply(
            status(opcode),
            count,
            tenant,
            "ingest",
            "r-$tenant",
            "source",
            if (candidate == 4) "beta.events" else "alpha.transactions",
            keys[index],
            values[index],
            tags[index],
            BROKER,
            "galadril-e2e",
            "s3-notification",
            "",
            "",
        )
    }
}

internal class KafkaLaneTest {
    private class Encoder(
        endpoint: KafkaEndpoint,
    ) : KafkaProducer(endpoint) {
        fun encode(frame: Exchange): ProducerRecord<*, *> = createRecord(frame, frame.message)
    }

    internal class Fixture(
        val context: DefaultCamelContext,
    ) : TracedAcquisition {
        val meters = SimpleMeterRegistry()
        val signals = IntakeMeters(meters, false)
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
        var observation = OBSERVATION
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

        override fun next(): Delivery? = Delivery.parse(pin, "raw", observation, body, tag)
    }

    private fun exercise(
        tracing: SdkTracerProvider? = null,
        source: TracedAcquisition? = null,
        block: Fixture.() -> Unit,
    ) {
        DefaultCamelContext().use { context ->
            if (tracing != null) {
                context.registry.bind("tracer", tracing.get("intake-test"))
                context.registry.bind("propagators", ContextPropagators.create(W3CTraceContextPropagator.getInstance()))
                val tracer = OpenTelemetryTracer()
                tracer.setExcludePatterns("*")
                tracer.init(context)
            }
            val fixture = Fixture(context)
            fixture.input.kafkaManualCommitFactory = DefaultKafkaManualCommitFactory()
            assertNull(context.addEndpoint(INPUT, fixture.input))
            assertNull(context.addEndpoint(OUTPUT, fixture.output))
            context.start()
            val lane =
                KafkaLane.open(context, source ?: fixture, subscription, fixture.signals) {
                    fixture.events += "halt"
                }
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
                val lane = KafkaLane.open(context, fixture, subscription, fixture.signals) { fixture.events += "halt" }
                assertNull(lane)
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
            val state = "a=" + "a".repeat(256) + ",b=" + "b".repeat(251)
            assertSame(headers, headers.add("tracestate", state.encodeToByteArray()))
            traceparent = parent.replace("abcdef-01", "abcde0-01")
            tracestate = "vendor=out"
            assertNull(receive(headers = headers).exception)
            assertEquals(parent to state, incoming)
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
        }
    }

    @Test
    fun refusesJsonBeforeSendingOrCommitting() {
        exercise {
            body = "{}".encodeToByteArray()
            assertNotNull(receive().exception)
            assertEquals(listOf("acquire", "READ", "PUBLISH", "halt"), events)
            assertEquals(listOf(false), completions)
            assertTrue(frames.isEmpty())
        }
    }

    @Test
    fun settlesOneNotificationAcrossDeniedAttachmentsRetiredCopiesAndTwoTenants() {
        val binding = MixedNotification()
        val source = checkNotNull(NativeAcquisition.connect(binding))
        exercise(source = source) {
            assertNull(receive().exception)
            assertEquals(listOf("send", "send", "send", "commit"), events)
            assertEquals(
                listOf(
                    Channel.CONFIG,
                    Channel.OPEN,
                    Channel.INSPECT,
                    Channel.READ,
                    Channel.INSPECT,
                    Channel.INSPECT,
                    Channel.READ,
                    Channel.RESOLVE,
                    Channel.PREPARE,
                    Channel.PUBLISH,
                    Channel.NEXT,
                    Channel.NEXT,
                    Channel.PUBLISHED,
                    Channel.INSPECT,
                    Channel.READ,
                    Channel.RESOLVE,
                    Channel.PREPARE,
                    Channel.REJECTED,
                    Channel.INSPECT,
                    Channel.READ,
                    Channel.RESOLVE,
                    Channel.PREPARE,
                    Channel.PUBLISH,
                    Channel.NEXT,
                    Channel.PUBLISHED,
                    Channel.SETTLED,
                ),
                binding.calls,
            )
            val encoded = frames.map { Encoder(output).encode(it) }
            assertEquals(listOf("alpha.transactions", "alpha.transactions", "beta.events"), encoded.map { it.topic() })
            assertEquals(listOf(0, 1, 2, 3, 4), binding.inspected)
            for ((index, record) in encoded.withIndex()) {
                val tenant = if (index == 2) "beta" else "alpha"
                val headers = record.headers()
                assertEquals(tenant, headers.lastHeader("galadril-tenant-id").value().decodeToString())
                assertEquals("r-$tenant", headers.lastHeader("galadril-pipeline-revision").value().decodeToString())
                val key = frames[index].message.getHeader(KafkaConstants.KEY, ByteArray::class.java)
                assertSame(key, record.key())
                assertEquals(binding.keys[index], key.decodeToString())
                assertArrayEquals(key, headers.lastHeader("ce_id").value())
                assertArrayEquals(binding.tags[index], headers.lastHeader("galadril-ingestion-mac").value())
                assertSame(binding.values[index], record.value())
            }
        }
    }

    @Test
    fun recoversTheFailedOffsetBeforeAcceptingItsDuplicateAndSuccessor() {
        val committed = mutableListOf<Int>()
        val commit = { offset: Int -> KafkaManualCommit { committed += offset } }
        exercise {
            assertNull(receive(commit = commit(1)).exception)
            observation = OBSERVATION_ID
            refused = true
            assertNotNull(receive(commit = commit(2)).exception)
            assertNotNull(receive(commit = commit(3)).exception)
            assertNotNull(receive(commit = commit(4)).exception)
            assertEquals(listOf(1), committed)
            assertEquals(listOf(true, false), completions)
            val failedKey = frames.last().message.getHeader(KafkaConstants.KEY, ByteArray::class.java)
            assertEquals(OBSERVATION_ID, failedKey.decodeToString())
        }
        exercise {
            for (offset in 2..4) {
                observation = if (offset == 4) OBSERVATION else OBSERVATION_ID
                assertNull(receive(commit = commit(offset)).exception)
            }
            val keys = frames.map { it.message.getHeader(KafkaConstants.KEY, ByteArray::class.java).decodeToString() }
            assertEquals(listOf(OBSERVATION_ID, OBSERVATION_ID, OBSERVATION), keys)
            assertEquals(listOf(1, 2, 3, 4), committed)
            assertEquals(3, events.count { it == "READ" })
            assertEquals(3, events.count { it == "PUBLISH" })
            assertEquals(3, events.count { it == "PUBLISHED" })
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
    fun translatesFailedSettlementUsingOnlyCanonicalCodes() {
        assertEquals(CamelTrace.Failure.INVALID_INPUT, settlementFailure(Outcome.INVALID_INPUT))
        assertEquals(CamelTrace.Failure.INVALID_RESULT, settlementFailure(Outcome.INVALID_RESULT))
        assertEquals(CamelTrace.Failure.DEADLINE_EXCEEDED, settlementFailure(Outcome.DEADLINE_EXCEEDED))
        assertEquals(CamelTrace.Failure.UNAVAILABLE, settlementFailure(Outcome.RETRY))
        assertEquals(CamelTrace.Failure.UNAVAILABLE, settlementFailure(Outcome.SETTLED))
    }

    @Test
    fun finishesOnlyAfterCommitAndEndsAnUnsettledSpanInError() {
        val statuses = mutableListOf<StatusCode>()
        val reasons = mutableListOf<String?>()
        val capture =
            object : SpanProcessor {
                override fun isStartRequired(): Boolean = false

                override fun onStart(
                    parentContext: Context,
                    span: ReadWriteSpan,
                ) = Unit

                override fun isEndRequired(): Boolean = true

                override fun onEnd(span: ReadableSpan) {
                    val data = span.toSpanData()
                    statuses += data.status.statusCode
                    reasons += data.attributes.get(AttributeKey.stringKey("galadril.error.code"))
                }
            }
        SdkTracerProvider.builder().addSpanProcessor(capture).build().use { provider ->
            exercise(provider) {
                val commit = KafkaManualCommit { assertTrue(statuses.isEmpty()) }
                assertNull(receive(commit = commit).exception)
                assertTrue(incoming.first.startsWith("00-"))
                assertEquals(listOf(StatusCode.UNSET), statuses)
                assertNotNull(receive(malformed = true).exception)
                assertEquals(listOf(StatusCode.UNSET, StatusCode.ERROR), statuses)
                assertEquals(listOf(null, "invalid_input"), reasons)
            }
        }
    }

    @Test
    fun recordsOneRouteAndOnlyAttemptedKafkaOperations() {
        exercise {
            assertNull(receive().exception)
            val route = "galadril.intake.route.duration"
            val first = meters.get(route).summary()
            assertEquals("success", first.id.getTag("galadril.intake.outcome"))
            assertEquals(1L, first.count())
            refused = true
            assertNotNull(receive().exception)
            assertNotNull(receive().exception)
            val operation = "galadril.intake.operation.duration"
            for (outcome in listOf("success", "retry")) {
                val key = "galadril.intake.outcome"
                val dispatch = meters.get(route).tag(key, outcome)
                assertEquals(1L, dispatch.summary().count())
                val publication = meters.get(operation).tag("galadril.intake.operation", "publish")
                assertEquals(1L, publication.tag(key, outcome).summary().count())
            }
            val commit = meters.get(operation).tag("galadril.intake.operation", "commit")
            assertEquals(1L, commit.summary().count())
            assertEquals(7, meters.meters.size)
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
            val attempt = meters.get("galadril.intake.operation.duration").tag("galadril.intake.operation", "commit")
            assertEquals(1L, attempt.tag("galadril.intake.outcome", "retry").summary().count())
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

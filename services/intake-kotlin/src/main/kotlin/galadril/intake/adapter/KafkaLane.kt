package galadril.intake.adapter

import galadril.intake.application.Clock
import galadril.intake.application.Ingest
import galadril.intake.application.Outcome
import galadril.intake.application.Publisher
import galadril.intake.domain.Delivery
import org.apache.camel.CamelContext
import org.apache.camel.Consumer
import org.apache.camel.Exchange
import org.apache.camel.Processor
import org.apache.camel.Producer
import org.apache.camel.component.kafka.KafkaConfiguration
import org.apache.camel.component.kafka.KafkaConstants
import org.apache.camel.component.kafka.KafkaEndpoint
import org.apache.camel.component.kafka.KafkaHeaderFilterStrategy
import org.apache.camel.component.kafka.consumer.KafkaManualCommit
import org.apache.camel.support.service.ServiceHelper
import org.apache.kafka.common.header.Headers
import org.apache.kafka.common.serialization.ByteArrayDeserializer
import org.apache.kafka.common.serialization.ByteArraySerializer
import java.util.Collections
import java.util.concurrent.ExecutionException

private const val DELIVERY_MS = 5000
private const val REQUEST_MS = 4000
private const val POLL_INTERVAL_MS = 3_600_000

private const val TRACE_LIMIT = 512
private val printable = Regex("[ -~]+")

/**
 * System time source used for bounded publication reservations.
 *
 * Invariant: The time base is monotonic within this process.
 * Errors: No external service is required.
 * Safety: Never compare values from different processes.
 */
public object MonotonicClock : Clock {
    /**
     * Reads the current monotonic time for the permit window.
     *
     * Invariant: Only differences between values are meaningful.
     * Errors: The system clock supplies a value on every call.
     * Safety: The value remains local to the acquisition lane.
     */
    override fun nanos(): Long = System.nanoTime()
}

/**
 * Owns one blocking Camel Kafka lane on a started Quarkus context.
 *
 * Invariant: Only operator-validated broker, group and notification names enter configuration.
 * Errors: Startup failures propagate. A failed record signals the supervisor through onFailure.
 * Safety: Construct and close on the supervisor thread. Never await shutdown inside the callback.
 *
 * @constructor Retains a fully assembled pair of Kafka clients.
 */
public class KafkaLane private constructor(
    private val producer: Producer,
    private val consumer: Consumer,
) : AutoCloseable {
    /**
     * Factory for exclusive lanes in a Quarkus managed context.
     *
     * Invariant: No incomplete client pair may start.
     * Errors: Missing clients prevent construction.
     * Safety: Call once per context before consumption begins.
     */
    public companion object {
        /**
         * Binds the acquisition session to two fixed Kafka endpoints.
         *
         * Invariant: Acquired data cannot supply component options or endpoint URIs.
         * Errors: Returns null for a missing client. Other setup failures propagate.
         * Safety: The callback must signal shutdown without waiting for the polling thread.
         */
        public fun open(
            context: CamelContext,
            source: TracedAcquisition,
            subscription: Subscription,
            onFailure: Runnable,
        ): KafkaLane? {
            val output = context.getEndpoint("kafka:bronze-output", KafkaEndpoint::class.java)
            output.configuration = publicationConfig(subscription.brokers)
            val producer = output.createProducer() ?: return null
            val ingest = Ingest(source, CloudPublisher(producer, source), MonotonicClock)

            val input = context.getEndpoint("kafka:bronze-ingress", KafkaEndpoint::class.java)
            input.configuration = notificationConfig(subscription)
            // Camel selects the no-op offset manager and creates a per-record synchronous
            // commit handle. Installing the sync manager would also commit on route error.
            input.kafkaManualCommitFactory = null
            val consumer = input.createConsumer(Settlement(ingest, source, onFailure))
            return if (consumer == null) null else KafkaLane(producer, consumer)
        }
    }

    /**
     * Starts the producer before any input can arrive.
     *
     * Invariant: One consumer thread processes one notification per poll.
     * Errors: Propagates initialization failures to the supervisor.
     * Safety: Call once inside a scope that guarantees close on partial startup.
     */
    public fun start() {
        producer.start()
        consumer.start()
    }

    /**
     * Stops input and then closes the producer.
     *
     * Invariant: Both stops are attempted even when the first fails.
     * Errors: Camel propagates the first shutdown error.
     * Safety: Close the acquisition session only after stopping this lane.
     */
    public override fun close() {
        ServiceHelper.stopService(listOf(consumer, producer))
    }
}

private fun notificationConfig(subscription: Subscription): KafkaConfiguration {
    val config = KafkaConfiguration()
    config.brokers = subscription.brokers
    config.groupId = subscription.group
    config.topic = subscription.notifications
    config.autoOffsetReset = "earliest"
    config.isAutoCommitEnable = false
    config.isAllowManualCommit = true
    config.isBreakOnFirstError = true
    config.maxPollRecords = 1
    config.maxPollIntervalMs = POLL_INTERVAL_MS
    config.additionalProperties = Collections.singletonMap("allow.auto.create.topics", "false")
    config.keyDeserializer = ByteArrayDeserializer::class.java.name
    config.valueDeserializer = ByteArrayDeserializer::class.java.name
    val filter = KafkaHeaderFilterStrategy()
    filter.setInFilterPattern("(?s).*")
    config.headerFilterStrategy = filter
    return config
}

private fun publicationConfig(brokers: String): KafkaConfiguration {
    val config = KafkaConfiguration()
    config.brokers = brokers
    config.isUseIterator = false
    config.keySerializer = ByteArraySerializer::class.java.name
    config.valueSerializer = ByteArraySerializer::class.java.name
    config.maxBlockMs = DELIVERY_MS
    config.setRequestTimeoutMs(REQUEST_MS)
    config.deliveryTimeoutMs = DELIVERY_MS
    return config
}

private class Settlement(
    private val ingest: Ingest,
    private val source: TracedAcquisition,
    private val onFailure: Runnable,
) : Processor {
    private var fenced = false

    /**
     * Latches failure before doing work and releases the latch only after synchronous commit.
     *
     * Invariant: No later commit can skip an unconfirmed notification.
     * Errors: Nonterminal results fail the exchange. Exceptions propagate after signaling shutdown.
     * Safety: Called on the single polling thread only. No incoming authority headers are used.
     */
    override fun process(exchange: Exchange) {
        if (fenced) {
            exchange.setException(IllegalStateException("Consumer fenced"))
            return
        }
        fenced = true
        try {
            if (!settle(exchange)) {
                exchange.setException(IllegalStateException("Notification unsettled"))
            }
        } finally {
            if (fenced) onFailure.run()
        }
    }

    private fun settle(exchange: Exchange): Boolean {
        val commit =
            when (val header = exchange.message.getHeader(KafkaConstants.MANUAL_COMMIT)) {
                is KafkaManualCommit -> header
                else -> return false
            }
        when (val headers = exchange.message.getHeader(KafkaConstants.HEADERS)) {
            is Headers -> source.parent(firstTrace(headers, "traceparent"), firstTrace(headers, "tracestate"))
            else -> source.parent("", "")
        }
        var committed = false
        try {
            if (consume(exchange) == Outcome.SETTLED) {
                commit.commit()
                committed = true
            }
        } finally {
            source.finish(committed)
        }
        fenced = !committed
        return committed
    }

    private fun consume(exchange: Exchange): Outcome =
        when (val value = exchange.message.body) {
            null -> ingest.consume(null)
            is ByteArray -> ingest.consume(value)
            else -> Outcome.RETRY
        }
}

private fun firstTrace(
    headers: Headers,
    name: String,
): String {
    for (header in headers) {
        if (header.key().equals(name, ignoreCase = true)) {
            return boundedTrace(header.value())
        }
    }
    return ""
}

private fun boundedTrace(bytes: ByteArray?): String {
    if (bytes == null || bytes.size > TRACE_LIMIT) return ""
    val field = bytes.decodeToString()
    return if (printable.matches(field)) field else ""
}

private class CloudPublisher(
    private val producer: Producer,
    private val source: TracedAcquisition,
) : Publisher {
    /**
     * Publishes exactly one authenticated value in Kafka binary CloudEvents mode.
     *
     * Invariant: Each exchange is new and uses the signed topic, key, coordinates and bytes.
     * Errors: A failed broker future returns false. Other exceptions fence the consumer.
     * Safety: Calls the blocking producer overload on the consumer thread only.
     */
    override fun publish(delivery: Delivery): Boolean {
        val frame = producer.endpoint.createExchange()
        val message = frame.message
        val parent = source.traceparent
        if (parent.isNotEmpty()) {
            message.setHeader("traceparent", parent.encodeToByteArray())
            val state = source.tracestate
            if (state.isNotEmpty()) message.setHeader("tracestate", state.encodeToByteArray())
        }
        val pin = delivery.publication
        val key = delivery.key.value.encodeToByteArray()
        message.body = delivery.value
        message.setHeader(KafkaConstants.OVERRIDE_TOPIC, delivery.topic)
        message.setHeader(KafkaConstants.KEY, key)
        message.setHeader("galadril-tenant-id", pin.tenant.value.encodeToByteArray())
        message.setHeader("galadril-pipeline-id", pin.pipeline.encodeToByteArray())
        message.setHeader("galadril-pipeline-revision", pin.revision.value.encodeToByteArray())
        message.setHeader("galadril-ingestion-mac", delivery.mac)
        message.setHeader("ce_specversion", "1.0".encodeToByteArray())
        message.setHeader("ce_id", key)
        message.setHeader("ce_source", "urn:galadril:intake".encodeToByteArray())
        message.setHeader("ce_type", "io.galadril.ingestion.observation.v1".encodeToByteArray())
        val media = if (delivery.value.first().toInt() == 0) "application/avro" else "application/json"
        message.setHeader("content-type", media.encodeToByteArray())
        return try {
            producer.process(frame)
            !frame.isFailed
        } catch (_: ExecutionException) {
            false
        }
    }
}

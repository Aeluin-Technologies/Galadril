package galadril.intake.adapter

import galadril.bindings.Channel
import galadril.bindings.Reply
import galadril.intake.application.Decision
import galadril.intake.application.Inspection
import galadril.intake.application.Phase
import galadril.intake.application.Preparation
import galadril.intake.domain.Delivery
import galadril.intake.domain.Publication
import galadril.intake.domain.Tenant
import java.nio.ByteBuffer

private val empty = ByteArray(0)

private fun text(value: String?): String = value.orEmpty()

private fun bytes(value: ByteArray?): ByteArray = value ?: empty

private fun command(phase: Phase): Int =
    when {
        phase == Phase.READ -> Channel.READ
        phase == Phase.PUBLISH -> Channel.PUBLISH
        phase == Phase.REJECTED -> Channel.REJECTED
        else -> Channel.PUBLISHED
    }

private fun publication(reply: Reply?): Publication? {
    if (reply == null || reply.status() != Channel.OK) return null
    return Publication.parse(text(reply.tenant()), text(reply.pipeline()), text(reply.revision()), text(reply.source()))
}

/**
 * Adapts the private binary Rust session to the synchronous acquisition port.
 *
 * Invariant: Only a validated connection can supply connector settings.
 * Errors: Dependency failures stay retryable. Pipe loss propagates to the consumer fence.
 * Safety: The caller owns the channel. Use one session per lane on its polling thread.
 *
 * @property subscription Approved bootstrap, group and single notification topic for this lane.
 */
public class NativeAcquisition private constructor(
    private val channel: Channel,
    public val subscription: Subscription,
) : TracedAcquisition {
    private var currentParent = ""
    private var currentState = ""

    /**
     * Reads the current observation's parent.
     *
     * Invariant: The carrier belongs to the last frame returned by this lane.
     * Errors: Missing context yields an empty string.
     * Safety: Use for trace correlation only.
     */
    public override val traceparent: String get() = currentParent

    /**
     * Returns vendor state attached to the outgoing trace.
     *
     * Invariant: Both trace fields are replaced on a frame handoff.
     * Errors: Missing state yields an empty string.
     * Safety: Never infer a principal from this field.
     */
    public override val tracestate: String get() = currentState

    /**
     * Replaces the upstream context before processing a notification.
     *
     * Invariant: The binding discards invalid field pairs.
     * Errors: A broken channel fences the consumer.
     * Safety: The carrier grants no permissions.
     */
    public override fun parent(
        traceparent: String,
        tracestate: String,
    ) {
        channel.parent(traceparent, tracestate)
    }

    /**
     * Releases the Rust notification context after its commit outcome is known.
     *
     * Invariant: Settlement cannot grant permission or publish an observation.
     * Errors: Channel errors propagate to the supervisor.
     * Safety: The single polling lane owns the active context.
     */
    public override fun finish(settled: Boolean) {
        channel.finish(settled)
    }

    /**
     * Decodes the complete bounded message before any inspection.
     *
     * Invariant: The count includes all eligible siblings.
     * Errors: Null prevents offset commit.
     * Safety: The channel borrows this payload for the duration of the call.
     */
    public override fun open(payload: ByteArray): Int? {
        val response = channel.exchange(Channel.OPEN, payload)
        return if (response.status() == Channel.OK) response.count() else null
    }

    /**
     * Requests immutable storage evidence for a single notification index.
     *
     * Invariant: Only an authoritative absence can retire an object.
     * Errors: Malformed tenant evidence is unavailable.
     * Safety: The private evidence stays inside the binding.
     */
    public override fun inspect(index: Int): Inspection {
        val position = ByteBuffer.allocate(Int.SIZE_BYTES).putInt(index).array()
        val response = channel.exchange(Channel.INSPECT, position)
        return when (response.status()) {
            Channel.ABSENT -> Inspection.Retired
            Channel.OK -> found(text(response.tenant()))
            else -> Inspection.Unavailable
        }
    }

    private fun found(value: String): Inspection {
        val tenant = Tenant.parse(value) ?: return Inspection.Unavailable
        return Inspection.Found(tenant)
    }

    /**
     * Reuses the original object evidence on every Gateway request.
     *
     * Invariant: The operation selects a phase and cannot supply its own route.
     * Errors: Only an explicit refusal is terminal.
     * Safety: The validated GOL projection and opaque handle never enter Camel.
     */
    public override fun permit(phase: Phase): Decision {
        val response = channel.exchange(command(phase), empty)
        if (response.status() == Channel.ABSENT) return Decision.Denied
        val publication = publication(response)
        return if (publication == null) Decision.Unavailable else Decision.Granted(publication)
    }

    /**
     * Resolves the exact admitted Registry publication.
     *
     * Invariant: No discovery fallback or latest revision is permitted.
     * Errors: Missing or ambiguous publication returns null.
     * Safety: The returned coordinates must match the initial read grant.
     */
    public override fun resolve(): Publication? = publication(channel.exchange(Channel.RESOLVE, empty))

    /**
     * Fetches and validates the whole object before requesting reservation.
     *
     * Invariant: Only a complete preparation yields a frame count.
     * Errors: Rejectable records remain distinct from transport errors.
     * Safety: No observation is transmitted during preparation.
     */
    public override fun prepare(): Preparation {
        val response = channel.exchange(Channel.PREPARE, empty)
        return when (response.status()) {
            Channel.OK -> Preparation.Ready(response.count())
            Channel.INVALID -> Preparation.Invalid
            else -> Preparation.Unavailable
        }
    }

    /**
     * Transfers ownership of the next authenticated frame.
     *
     * Invariant: Only prepared bytes under a live reservation can leave the binding.
     * Errors: Invalid headers or unknown coordinates return null and fence settlement.
     * Safety: No serializer may modify the bytes before the acknowledged send.
     */
    public override fun next(): Delivery? {
        val response = channel.exchange(Channel.NEXT, empty)
        val pin = publication(response) ?: return null
        currentParent = text(response.traceparent())
        currentState = text(response.tracestate())
        return Delivery.parse(
            pin,
            text(response.topic()),
            text(response.key()),
            bytes(response.value()),
            bytes(response.mac()),
        )
    }

    /**
     * Admits a single trusted connector configuration.
     *
     * Invariant: Only operator-owned deployments can create a session.
     * Errors: Unknown bootstrap data prevents startup.
     * Safety: The binding verifies all upstream addresses before opening clients.
     */
    public companion object {
        /**
         * Validates the broker projection before constructing Camel endpoints.
         *
         * Invariant: Group, bootstrap server and notification topic are allowlisted.
         * Errors: Null indicates unavailable dependencies or an invalid configuration.
         * Safety: The caller must close the channel even when setup fails.
         */
        public fun connect(channel: Channel): NativeAcquisition? {
            val config = channel.exchange(Channel.CONFIG, empty)
            if (config.status() != Channel.OK) return null
            val subscription =
                Subscription.parse(text(config.brokers()), text(config.group()), text(config.notifications()))
            return if (subscription == null) null else NativeAcquisition(channel, subscription)
        }
    }
}

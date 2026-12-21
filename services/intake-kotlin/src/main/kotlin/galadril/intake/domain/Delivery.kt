package galadril.intake.domain

private const val MAC_BYTES = 32
private const val MAX_FRAME_BYTES = 983_040
private const val AVRO_HEADER_BYTES = 5
private val observationId = Regex("[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
private const val CONTROL = """pipeline\.(commands|results|lineage|dead-letter)\."""
private val destination = Regex("""(?!__|\.{1,2}$|s3-notification$|$CONTROL)[a-zA-Z0-9_.-]{1,249}""")

/**
 * Deterministic identity assigned by the shared Bronze projection.
 *
 * Invariant: The observation key is a canonical version five UUID.
 * Errors: A malformed identifier has no representation.
 * Safety: Replays reuse the key. Deduplication also requires the publication and effect.
 *
 * @property value Canonical lowercase identity used as the partition key.
 */
public class Observation private constructor(
    public val value: String,
) {
    /**
     * Validates the canonical representation supplied by the codec.
     *
     * Invariant: No alternate textual representation is accepted.
     * Errors: Invalid inputs yield no observation.
     * Safety: Matching uses constant bounded fields.
     */
    public companion object {
        /**
         * Accepts the exact signed partition key.
         *
         * Invariant: Both version and variant must match.
         * Errors: Returns null for malformed identifiers.
         * Safety: Never recomputes or replaces the codec's identity.
         */
        public fun parse(value: String): Observation? = if (observationId.matches(value)) Observation(value) else null
    }
}

/**
 * One complete record prepared for an acknowledged delivery.
 *
 * Invariant: Publication, destination, key, payload and tag travel together.
 * Errors: Invalid wire shapes fail construction.
 * Safety: Exclusive ownership transfers from codec to publisher. Neither array may be mutated.
 *
 * @property publication Coordinates of the writer.
 * @property topic Exact destination selected by Registry.
 * @property key Stable identity of the observation.
 * @property value Complete serialized record including any schema header.
 * @property mac Authentication tag over the original transport inputs.
 */
public class Delivery private constructor(
    public val publication: Publication,
    public val topic: String,
    public val key: Observation,
    public val value: ByteArray,
    public val mac: ByteArray,
) {
    /**
     * Structural boundary for signed records.
     *
     * Invariant: Only prepared frames can enter the delivery loop.
     * Errors: Invalid arguments yield no delivery.
     * Safety: The trusted signer and downstream verifier own authentication.
     */
    public companion object {
        /**
         * Accepts a frame from the canonical writer without reserialization.
         *
         * Invariant: The destination is bounded and excludes internal topics.
         * Errors: Returns null for invalid keys, destinations, frame shapes or tag lengths.
         * Safety: Transfers both buffers by reference. Never treats the tag length as proof.
         */
        public fun parse(
            publication: Publication,
            topic: String,
            key: String,
            value: ByteArray,
            mac: ByteArray,
        ): Delivery? {
            val identity = Observation.parse(key) ?: return null
            return if (destination.matches(topic) && mac.size == MAC_BYTES && validFrame(value)) {
                Delivery(publication, topic, identity, value, mac)
            } else {
                null
            }
        }

        private fun validFrame(bytes: ByteArray): Boolean {
            if (bytes.size !in 2..MAX_FRAME_BYTES) return false
            return when (bytes.first().toInt()) {
                0 -> bytes.size >= AVRO_HEADER_BYTES
                '{'.code -> bytes.last().toInt() == '}'.code
                else -> false
            }
        }
    }
}

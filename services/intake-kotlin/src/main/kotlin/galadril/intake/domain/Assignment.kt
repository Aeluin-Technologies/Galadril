package galadril.intake.domain

private const val MAX_SOURCES = 32
private val sourceName = Regex("[a-z][a-z0-9_-]{0,62}")

/**
 * A single source generation in one worker's authenticated snapshot.
 *
 * Invariant: A probe is always leased. Desired state alone never authorizes a read.
 * Errors: Invalid assignment fields fail parsing.
 * Safety: The adapter retains the lease secret and immutable connection details.
 *
 * @property id Source name local to the isolated tenant.
 * @property version Positive generation of the immutable Registry declaration.
 * @property leased Whether the Gateway supplied a lease for this poll.
 * @property probe Whether this is a one-shot test without capture.
 */
public class Assignment private constructor(
    public val id: String,
    public val version: Long,
    public val leased: Boolean,
    public val probe: Boolean,
) {
    /**
     * Validates assignment metadata.
     *
     * Invariant: Names are case-sensitive Registry slugs.
     * Errors: Invalid inputs yield no assignment.
     * Safety: No user configuration is evaluated.
     */
    public companion object {
        /**
         * Parse a generation from the authenticated control plane.
         *
         * Invariant: A positive generation identifies one immutable configuration.
         * Errors: Returns null for invalid coordinates or an unleased probe.
         * Safety: Lease presence is valid only for this poll.
         */
        public fun parse(
            id: String,
            version: Long,
            leased: Boolean,
            probe: Boolean,
        ): Assignment? =
            when {
                !sourceName.matches(id) || version <= 0 -> null
                probe && !leased -> null
                else -> Assignment(id, version, leased, probe)
            }
    }
}

/**
 * The complete desired state for an isolated worker.
 *
 * Invariant: At most one lease and one generation per source.
 * Errors: Any conflict invalidates the entire snapshot.
 * Safety: The index is privately owned and contains no credentials.
 *
 * @property lease The only assignment eligible to run, if present.
 */
public class Desired private constructor(
    private val sources: Map<String, Assignment>,
    public val lease: Assignment?,
) {
    /**
     * Resolve desired state for a previously seen source.
     *
     * Invariant: Only the exact source name can match.
     * Errors: Returns null after removal or revocation.
     * Safety: Lookup does not grant authorization.
     */
    public fun find(id: String): Assignment? = sources[id]

    /**
     * Compare generations with the last accepted snapshot, including idle sources.
     *
     * Invariant: A source present in both snapshots must never move backwards.
     * Errors: Returns true on the first older generation.
     * Safety: Gateway owns durable fencing across restarts and source removals.
     */
    public fun regresses(previous: Desired?): Boolean {
        for (item in sources.values) {
            val known = previous?.find(item.id)
            if (known != null && item.version < known.version) return true
        }
        return false
    }

    /**
     * Constructs complete snapshots without borrowing mutable caller collections.
     *
     * Invariant: One lease covers at most one read.
     * Errors: An invalid snapshot has no usable subset.
     * Safety: Storage is bounded by the tenant source limit.
     */
    public companion object {
        /**
         * Check the assignment set before any new work.
         *
         * Invariant: An empty snapshot removes all prior routes.
         * Errors: Returns null for capacity violations, duplicate names or multiple leases.
         * Safety: The caller must exclusively own the input during validation.
         */
        public fun parse(items: List<Assignment>): Desired? = if (items.size <= MAX_SOURCES) index(items) else null

        private fun index(items: List<Assignment>): Desired? {
            val sources = LinkedHashMap<String, Assignment>()
            var lease: Assignment? = null
            for (item in items) {
                if (sources.put(item.id, item) != null || (item.leased && lease != null)) return null
                if (item.leased) lease = item
            }
            return Desired(sources, lease)
        }
    }
}

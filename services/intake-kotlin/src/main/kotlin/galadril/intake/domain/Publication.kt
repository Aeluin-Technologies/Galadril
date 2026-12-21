package galadril.intake.domain

private const val MAX_SOURCE_BYTES = 256
private val tenantId = Regex("[A-Za-z0-9_-]{1,64}")
private val deploymentId = Regex("[A-Za-z0-9_-]{1,128}")
private val sourceId = Regex("""(?U)(?!\s)[^\p{Cc}\p{Cs}]{1,255}(?<!\s)""")

/**
 * Isolation scope of an admitted upload.
 *
 * Invariant: The identifier is a single ASCII tenant segment.
 * Errors: Only [parse] can construct a tenant.
 * Safety: Syntax alone confers no authority.
 *
 * @property value Exact case-sensitive segment.
 */
public class Tenant private constructor(
    public val value: String,
) {
    /**
     * Tenant validation boundary.
     *
     * Invariant: All identifiers retain their original spelling.
     * Errors: Invalid segments have no tenant representation.
     * Safety: Matching uses a bounded character class.
     */
    public companion object {
        /**
         * Validates one tenant identifier.
         *
         * Invariant: One through 64 ASCII letters, digits, underscores or hyphens.
         * Errors: Returns null for invalid segments.
         * Safety: Never trims or normalizes a caller's input.
         */
        public fun parse(value: String): Tenant? = if (tenantId.matches(value)) Tenant(value) else null
    }
}

/**
 * Immutable deployment revision.
 *
 * Invariant: The publication parser validates this segment before construction.
 * Errors: Invalid revisions fail publication parsing.
 * Safety: Treat the revision as opaque, without ordering or fallback.
 *
 * @property value Original revision identifier.
 */
public class Revision internal constructor(
    public val value: String,
)

/**
 * The unique source within a published pipeline.
 *
 * Invariant: Construction requires a Gateway and Vision compatible identifier.
 * Errors: Malformed source names fail publication parsing.
 * Safety: Source names are opaque and never evaluated as endpoints.
 *
 * @property value Case-sensitive source name.
 */
public class Source internal constructor(
    public val value: String,
)

/**
 * Coordinates shared by the read permit, resolved route, delivery and receipts.
 *
 * Invariant: All four components are mandatory.
 * Errors: Malformed coordinates have no publication representation.
 * Safety: Does not capture the private authorization locator.
 *
 * @property tenant Admitted tenant scope.
 * @property pipeline Logical pipeline identifier.
 * @property revision Immutable deployment revision.
 * @property source Source selected by Gateway.
 */
public class Publication private constructor(
    public val tenant: Tenant,
    public val pipeline: String,
    public val revision: Revision,
    public val source: Source,
) {
    /**
     * Compares a subsequent decision with the original read grant.
     *
     * Invariant: Every coordinate must be identical.
     * Errors: Returns false for any substitution.
     * Safety: Equality never replaces a live authorization check.
     */
    public fun sameRoute(other: Publication): Boolean =
        tenant.value == other.tenant.value &&
            pipeline == other.pipeline &&
            revision.value == other.revision.value &&
            source.value == other.source.value

    /**
     * Validates the shared Gateway, Registry and Vision coordinates.
     *
     * Invariant: No implicit revision selection is supported.
     * Errors: Invalid coordinates yield no publication.
     * Safety: Independent of all remote infrastructure.
     */
    public companion object {
        /**
         * Checks a route without resolving or authorizing it.
         *
         * Invariant: Sources fit both Gateway's UTF-8 byte limit and Vision's character limit.
         * Errors: Returns null on malformed or incomplete coordinates.
         * Safety: Byte counting follows a bounded scalar check.
         */
        public fun parse(
            tenant: String,
            pipeline: String,
            revision: String,
            source: String,
        ): Publication? {
            val scope = Tenant.parse(tenant) ?: return null
            return when {
                !deploymentId.matches(pipeline) || !deploymentId.matches(revision) -> null
                !sourceId.matches(source) || source.encodeToByteArray().size > MAX_SOURCE_BYTES -> null
                else -> Publication(scope, pipeline, Revision(revision), Source(source))
            }
        }
    }
}

package galadril.intake.adapter

private val groups = setOf("galadril-e2e", "galadril-pipeline")

/**
 * A code-owned Kafka input and its offset namespace.
 *
 * Invariant: The bootstrap server and topic are the provisioned Redpanda pair.
 * Errors: Invalid settings prevent subscription.
 * Safety: The caller must receive these settings from operator configuration.
 *
 * @property brokers Fixed Kafka bootstrap server.
 * @property group Consumer group for the selected deployment.
 * @property notifications Topic carrying the untrusted S3 notifications.
 */
public class Subscription private constructor(
    public val brokers: String,
    public val group: String,
    public val notifications: String,
) {
    /**
     * Validates the connector settings against the supported deployments.
     *
     * Invariant: One input topic is configured per group.
     * Errors: Unknown deployments return null.
     * Safety: No parameter can contain a Camel endpoint option.
     */
    public companion object {
        /**
         * Matches all three raw configuration values exactly.
         *
         * Invariant: All values must match provisioned settings.
         * Errors: A malformed or unapproved string returns null.
         * Safety: No host resolution or environment expansion occurs here.
         */
        public fun parse(
            brokers: String,
            group: String,
            notifications: String,
        ): Subscription? =
            if (brokers == "redpanda:9092" && notifications == "s3-notification" && group in groups) {
                Subscription(brokers, group, notifications)
            } else {
                null
            }
    }
}

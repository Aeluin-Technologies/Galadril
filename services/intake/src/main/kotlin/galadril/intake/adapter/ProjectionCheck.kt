package galadril.intake.adapter

import galadril.bindings.Channel

private const val REPETITIONS = 128
private const val PROJECTION =
    """{"tenant":"laboratory","ontology_id":"lab.samples","symbol_key":"lab.samples::Sample",
       "generation":"902bc87324ef4c28912f48eb5480cd0d","block_id":"process",
       "source_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
       "fingerprint":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}"""

/**
 * Exercises the linked Rust projection decoder without requesting a permit.
 *
 * Invariant: Each valid projection must succeed after rejection of a foreign tenant.
 * Errors: Returns one for an unexpected result. Transport failures propagate.
 * Safety: The caller owns a dedicated probe session with no deployment credentials.
 */
public fun verifyProjection(channel: Channel): Int {
    val valid = PROJECTION.encodeToByteArray()
    val foreign = PROJECTION.replace("laboratory", "foreign").encodeToByteArray()
    var completed = 0
    while (completed < REPETITIONS) {
        if (channel.exchange(Channel.PROBE, foreign).status() != Channel.UNAVAILABLE ||
            channel.exchange(Channel.PROBE, valid).status() != Channel.OK
        ) {
            return 1
        }
        completed += 1
    }
    return 0
}

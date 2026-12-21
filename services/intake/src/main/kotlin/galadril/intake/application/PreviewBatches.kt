package galadril.intake.application

import galadril.intake.domain.RowCount

/**
 * Outcome of a synthetic batch preview.
 *
 * Invariant: Only a successful preview has a batch count.
 * Errors: [Rejected] represents an invalid input.
 * Safety: Neither outcome authorizes delivery or contains row data.
 */
public sealed interface Preview {
    /**
     * Computed batch count for a validated input.
     *
     * Invariant: The count is positive.
     * Errors: Created only after validation.
     * Safety: Retains only an immutable scalar.
     *
     * @property batches Minimum number of batches required.
     */
    public class Planned internal constructor(
        public val batches: Int,
    ) : Preview

    /**
     * Missing or invalid row count.
     *
     * Invariant: All invalid counts have this same outcome.
     * Errors: No recovery attempted.
     * Safety: The rejected input is discarded.
     */
    public object Rejected : Preview
}

/**
 * Computes a preview without reading or publishing rows.
 *
 * Invariant: Each call is independent.
 * Errors: Invalid counts produce a typed rejection.
 * Safety: Stateless and safe for concurrent calls.
 *
 * @constructor Creates an isolated preview use case.
 */
public class PreviewBatches {
    /**
     * Plans a synthetic row count.
     *
     * Invariant: A plan exists only for a valid row count.
     * Errors: Returns [Preview.Rejected] for absent or invalid counts.
     * Safety: Constant time and space with no external effects.
     */
    public fun plan(rows: Int?): Preview {
        val count = RowCount.parse(rows) ?: return Preview.Rejected
        return Preview.Planned(count.batches())
    }
}

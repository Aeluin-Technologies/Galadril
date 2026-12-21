package galadril.intake.domain

/**
 * Number of synthetic rows to group for a preview.
 *
 * Invariant: A preview always has at least one row.
 * Errors: [parse] rejects nonpositive and absent counts.
 * Safety: The immutable count retains no row data.
 */
public class RowCount private constructor(
    private val rows: Int,
) {
    /**
     * Returns the minimum number of synthetic batches with capacity 32.
     *
     * Invariant: Only the last batch may have spare capacity.
     * Errors: None for validated counts.
     * Safety: Subtracting before division avoids overflow even at the largest Int.
     */
    public fun batches(): Int = (rows - 1) / BATCH_SIZE + 1

    /**
     * Validates candidate counts.
     *
     * Invariant: Construction passes through [parse].
     * Errors: Invalid counts yield null.
     * Safety: No shared mutable state.
     */
    public companion object {
        private const val BATCH_SIZE = 32

        /**
         * Creates a count for the synthetic preview.
         *
         * Invariant: Positive inputs retain their exact value.
         * Errors: Returns null for absent, zero or negative counts.
         * Safety: Constant space independent of input magnitude.
         */
        public fun parse(rows: Int?): RowCount? = if (rows != null && rows > 0) RowCount(rows) else null
    }
}

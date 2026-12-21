package fixtures

/** Returns the immutable fixture marker without performing I/O. */
public fun documentedPublicContract(): String = marker()

private fun marker(): String = "fixture"

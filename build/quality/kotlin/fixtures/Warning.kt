package galadril.negative

@Deprecated("negative warning fixture")
private fun obsolete(): Int = 0

internal fun usesObsolete(): Int = obsolete()

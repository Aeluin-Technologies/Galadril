package galadril.intake.interop

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import java.nio.file.Path
import java.util.concurrent.TimeUnit

/** Exercises the Rust compiler on synthetic source without granting ingestion authority. */
internal class GolInteropTest {
    @Test
    fun rejectsMalformedSource() {
        assertEquals(Outcome.SYNTAX, compile("ontology"))
    }

    @Test
    fun reportsTypeMismatchForOutOfRangeLiteral() {
        assertEquals(Outcome.TYPE_MISMATCH, compile(module("-129")))
    }

    @Test
    fun acceptsMinimumSignedByte() {
        assertEquals(Outcome.ACCEPTED, compile(module("-128")))
    }

    private fun module(literal: String): String =
        """
        ontology graph version "1.0.0" {
            entity Item { field mark: i8; }
            derive Minimum on Item.mark: i8 = $literal;
        }
        """.trimIndent()
}

private const val DEADLINE_SECONDS = 5L
private const val MAX_SOURCE_BYTES = 1024

private const val SYNTAX_EXIT = 20
private const val MISMATCH_EXIT = 21

private enum class Outcome(
    val status: Int,
) {
    ACCEPTED(0),
    SYNTAX(SYNTAX_EXIT),
    TYPE_MISMATCH(MISMATCH_EXIT),
}

private fun compile(source: String): Outcome {
    val bytes = source.encodeToByteArray()
    require(bytes.size in 1..MAX_SOURCE_BYTES)
    val executable: Path = Path.of(checkNotNull(System.getProperty("galadril.gol.probe"))).toAbsolutePath()
    val child =
        ProcessBuilder(executable.toString())
            .apply { environment().clear() }
            .redirectOutput(ProcessBuilder.Redirect.DISCARD)
            .redirectError(ProcessBuilder.Redirect.DISCARD)
            .start()
    try {
        child.outputStream.use { it.write(bytes) }
        check(child.waitFor(DEADLINE_SECONDS, TimeUnit.SECONDS)) { "GOL probe timed out" }
        val status = child.exitValue()
        return Outcome.entries.singleOrNull { it.status == status }
            ?: error("Unexpected GOL probe exit code $status")
    } finally {
        if (child.isAlive) {
            check(child.destroyForcibly().waitFor(DEADLINE_SECONDS, TimeUnit.SECONDS)) { "GOL probe did not exit" }
        }
    }
}

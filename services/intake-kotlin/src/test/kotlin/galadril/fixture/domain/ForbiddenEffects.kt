package galadril.fixture.domain

import java.io.File

/** Bytecode-only negative controls. Architecture tests never invoke these methods. */
internal class ForbiddenEffects {
    fun environment(name: String): String? = System.getenv(name)

    fun contents(file: File): String = file.readText()
}

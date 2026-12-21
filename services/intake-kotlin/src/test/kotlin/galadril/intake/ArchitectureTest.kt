package galadril.intake

import com.tngtech.archunit.base.DescribedPredicate
import com.tngtech.archunit.core.domain.JavaClass
import com.tngtech.archunit.core.importer.ClassFileImporter
import com.tngtech.archunit.lang.syntax.ArchRuleDefinition.classes
import galadril.fixture.domain.ForbiddenDependency
import galadril.fixture.domain.ForbiddenEffects
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.nio.file.Path

private val runtimeTypes =
    setOf(
        "[B",
        "java.lang.CharSequence",
        "java.lang.Enum",
        "java.lang.Exception",
        "java.lang.Object",
        "java.lang.Integer",
        "java.lang.Number",
        "java.lang.String",
        "java.util.Collection",
        "java.util.Iterator",
        "java.util.LinkedHashMap",
        "java.util.List",
        "java.util.Map",
        "kotlin.Metadata",
        "kotlin.NoWhenBranchMatchedException",
        "kotlin.collections.ArraysKt",
        "kotlin.enums.EnumEntries",
        "kotlin.enums.EnumEntriesKt",
        "kotlin.jvm.internal.DefaultConstructorMarker",
        "kotlin.jvm.internal.Intrinsics",
        "kotlin.text.Regex",
        "kotlin.text.StringsKt",
        "org.jetbrains.annotations.NotNull",
        "org.jetbrains.annotations.Nullable",
    )

/** Checks compiled dependencies and proves that a reversed edge fails the rule. */
internal class ArchitectureTest {
    private fun coreRule(layer: String) =
        classes()
            .that()
            .resideInAPackage("..$layer..")
            .should()
            .onlyDependOnClassesThat(
                object : DescribedPredicate<JavaClass>("pure $layer dependencies") {
                    override fun test(candidate: JavaClass): Boolean =
                        candidate.name in runtimeTypes ||
                            candidate.packageName == "galadril.intake.domain" ||
                            candidate.packageName == "galadril.intake.$layer"
                },
            )

    @Test
    fun restrictsOutwardDependencies() {
        val jars = checkNotNull(System.getenv("INTAKE_ARCHIVE_PATHS")).split(' ')
        val production = ClassFileImporter().importUrls(jars.map { Path.of(it).toUri().toURL() })
        coreRule("domain").check(production)
        coreRule("application").check(production)
        classes()
            .that()
            .resideInAPackage("..adapter..")
            .should()
            .onlyDependOnClassesThat()
            .resideInAnyPackage(
                "galadril.intake.application..",
                "galadril.intake.adapter..",
                "galadril.intake.domain..",
                "org.apache.camel..",
                "org.apache.kafka..",
                "java.lang..",
                "java.util",
                "java.util.concurrent",
                "java.io",
                "java.nio",
                "galadril.bindings",
                "galadril.acquisition",
                "galadril.telemetry",
                "kotlin..",
                "org.jetbrains.annotations..",
            ).check(production)
    }

    @Test
    fun rejectsCompositionInTheDomain() {
        val fixture = ClassFileImporter().importClasses(ForbiddenDependency::class.java)
        val violation = assertThrows(AssertionError::class.java) { coreRule("domain").check(fixture) }
        assertTrue(violation.message.orEmpty().contains("galadril.intake.composition.PreviewRoute"))
    }

    @Test
    fun rejectsEnvironmentAndFileAccessInTheDomain() {
        val fixture = ClassFileImporter().importClasses(ForbiddenEffects::class.java)
        val violation = assertThrows(AssertionError::class.java) { coreRule("domain").check(fixture) }
        assertTrue(violation.message.orEmpty().contains("java.lang.System.getenv"))
        assertTrue(violation.message.orEmpty().contains("kotlin.io.FilesKt"))
    }
}

package galadril.intake

import galadril.intake.application.Preview
import galadril.intake.application.PreviewBatches
import galadril.intake.composition.PreviewMain
import galadril.intake.composition.PreviewRoute
import io.kotest.common.ExperimentalKotest
import io.kotest.property.Arb
import io.kotest.property.PropTestConfig
import io.kotest.property.arbitrary.int
import io.kotest.property.checkAll
import kotlinx.coroutines.runBlocking
import org.apache.camel.CamelContext
import org.apache.camel.Exchange
import org.apache.camel.Message
import org.apache.camel.ProducerTemplate
import org.apache.camel.builder.RouteBuilder
import org.apache.camel.impl.DefaultCamelContext
import org.apache.camel.model.ProcessDefinition
import org.apache.camel.quarkus.core.CamelRuntime
import org.apache.camel.support.DefaultExchange
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.util.logging.Handler
import java.util.logging.LogRecord
import java.util.logging.Logger

private const val FULL_BATCH = 32
private const val MAX_BATCH_COUNT = 67_108_864
private const val CASES = 512
private const val SEED = 20261220L

/** Checks the synthetic preview from the in-process consumer through the domain. */
internal class PreviewTest {
    @Test
    fun runsOnlyTheFixedLocalProcessor() {
        DefaultCamelContext().use { context ->
            context.addRoutes(PreviewRoute())
            context.start()
            val route = context.routeDefinitions.single()
            assertEquals("intake-preview", context.routes.single().id)
            assertEquals("direct:intake-preview", route.input.uri)
            assertTrue(route.outputs.single() is ProcessDefinition)

            val logger = Logger.getLogger(PreviewMain::class.java.name)
            val messages = mutableListOf<String>()
            val observer =
                object : Handler() {
                    override fun publish(record: LogRecord) {
                        messages += record.message
                    }

                    override fun flush() = Unit

                    override fun close() = Unit
                }
            logger.addHandler(observer)
            try {
                assertEquals(0, runPreview(context))
                assertEquals(listOf("Intake preview passed"), messages)
            } finally {
                logger.removeHandler(observer)
            }
        }
    }

    @Test
    fun stopsAfterPartialStartup() {
        val events = mutableListOf<String>()
        val runtime =
            object : CamelRuntime {
                override fun start(vararg args: String) {
                    events += "start"
                    error("Startup fixture")
                }

                override fun getCamelContext(): CamelContext = error("Unexpected request")

                override fun stop() {
                    events += "stop"
                }

                override fun waitForExit(): Int = error("Unexpected wait")
            }
        val failure =
            assertThrows(IllegalStateException::class.java) {
                assertEquals(0, PreviewMain(runtime).run())
            }
        assertEquals("Startup fixture", failure.message)
        assertEquals(listOf("start", "stop"), events)
    }

    @Test
    fun rejectsMissingFrameworkObjects() {
        DefaultCamelContext().use { context ->
            context.addRoutes(PreviewRoute())
            context.start()
            val route = context.routeDefinitions.single()
            val processor = route.outputs.filterIsInstance<ProcessDefinition>().single()
            val exchange =
                object : Exchange by DefaultExchange(context) {
                    override fun getMessage(): Message? = null
                }
            processor.processor.process(exchange)
            assertTrue(exchange.exception is IllegalStateException)
            assertEquals(1, runPreview(context, missingProducer = true))
        }
    }

    private fun runPreview(
        context: CamelContext,
        missingProducer: Boolean = false,
    ): Int {
        val events = mutableListOf<String>()
        val runtime =
            object : CamelRuntime {
                override fun start(vararg args: String) {
                    assertTrue(args.isEmpty())
                    events += "start"
                }

                override fun getCamelContext(): CamelContext {
                    events += "context"
                    return object : CamelContext by context {
                        override fun createProducerTemplate(): ProducerTemplate? {
                            if (missingProducer) return null
                            val original = context.createProducerTemplate()
                            return object : ProducerTemplate by original {
                                override fun close() {
                                    original.close()
                                    events += "close"
                                }
                            }
                        }
                    }
                }

                override fun stop() {
                    events += "stop"
                }

                override fun waitForExit(): Int = 1
            }
        val result = PreviewMain(runtime).run("ignored")
        val expected =
            if (missingProducer) {
                listOf("start", "context", "stop")
            } else {
                listOf("start", "context", "close", "stop")
            }
        assertEquals(expected, events)
        return result
    }

    @Test
    fun rejectsAnUnexpectedPreview() {
        verifyFailure(Preview.Rejected)
        verifyFailure(PreviewBatches().plan(1))
    }

    private fun verifyFailure(response: Preview) {
        DefaultCamelContext().use { context ->
            context.addRoutes(
                object : RouteBuilder() {
                    override fun configure() {
                        val route =
                            from("direct:intake-preview").process { exchange ->
                                assertEquals(FULL_BATCH + 1, exchange.message.body)
                                exchange.message.body = response
                            }
                        assertEquals(1, route.outputs.size)
                    }
                },
            )
            context.start()
            assertEquals(1, runPreview(context))
        }
    }

    @Test
    fun previewsWithoutConvertingUntrustedBodies() {
        DefaultCamelContext().use { context ->
            context.addRoutes(PreviewRoute())
            context.start()
            context.createProducerTemplate().use { template ->
                fun preview(rows: Int?): Preview =
                    template.requestBody(
                        "direct:intake-preview?block=false",
                        rows,
                        Preview::class.java,
                    )

                fun batches(rows: Int): Int {
                    val result = preview(rows)
                    check(result is Preview.Planned)
                    return result.batches
                }

                assertEquals(1, batches(1))
                assertEquals(1, batches(FULL_BATCH))
                assertEquals(2, batches(FULL_BATCH + 1))
                assertEquals(MAX_BATCH_COUNT, batches(Int.MAX_VALUE))
                assertEquals(Preview.Rejected, preview(0))
                assertEquals(Preview.Rejected, preview(Int.MIN_VALUE))
                assertEquals(Preview.Rejected, preview(null))
                assertEquals(
                    Preview.Rejected,
                    template.requestBody("direct:intake-preview?block=false", "32", Preview::class.java),
                )
            }
        }
    }

    @Test
    @OptIn(ExperimentalKotest::class)
    fun requiresTheSmallestSufficientNumberOfBatches() {
        val preview = PreviewBatches()
        val samples =
            runBlocking {
                checkAll(
                    PropTestConfig(iterations = CASES, seed = SEED),
                    Arb.int(1..Int.MAX_VALUE),
                    Arb.int(Int.MIN_VALUE..0),
                ) { rows, invalid ->
                    val result = preview.plan(rows)
                    check(result is Preview.Planned)
                    val capacity = result.batches.toLong() * FULL_BATCH
                    check(capacity >= rows && capacity - FULL_BATCH < rows)
                    assertEquals(Preview.Rejected, preview.plan(invalid))
                }
            }
        assertEquals(CASES, samples.successes())
    }
}

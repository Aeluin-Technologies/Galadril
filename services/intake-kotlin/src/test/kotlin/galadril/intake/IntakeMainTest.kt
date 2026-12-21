package galadril.intake

import galadril.bindings.Channel
import galadril.bindings.Reply
import galadril.intake.composition.IntakeMain
import galadril.intake.composition.PreviewRoute
import io.micrometer.core.instrument.simple.SimpleMeterRegistry
import io.quarkus.runtime.Application
import io.quarkus.runtime.ApplicationLifecycleManager
import org.apache.camel.CamelContext
import org.apache.camel.Producer
import org.apache.camel.component.kafka.KafkaEndpoint
import org.apache.camel.impl.DefaultCamelContext
import org.apache.camel.quarkus.core.CamelRuntime
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

internal class IntakeMainTest {
    private class Runtime(
        val context: CamelContext?,
    ) : CamelRuntime {
        val actions = mutableListOf<String>()
        var onWait: () -> Unit = {}

        override fun start(vararg args: String) {
            assertTrue(args.isEmpty())
            actions += "start"
        }

        override fun stop() {
            actions += "stop"
        }

        override fun getCamelContext(): CamelContext? = context

        override fun waitForExit(): Int {
            actions += "wait"
            onWait()
            return 7
        }
    }

    @Test
    fun requiresEveryPositiveAndNegativeProjection() {
        for (failAt in listOf(1, 2, 255, 256, 257)) {
            val link = NativeAcquisitionTest.Binding()
            val probe =
                object : Channel by link {
                    override fun exchange(
                        opcode: Int,
                        bytes: ByteArray,
                    ): Reply {
                        assertEquals(Channel.PROBE, opcode)
                        val accepted = link.calls.size % 2 == 1
                        assertEquals(accepted, bytes.decodeToString().contains("laboratory"))
                        val positive = accepted != (link.calls.size + 1 == failAt)
                        link.status = if (positive) Channel.OK else Channel.UNAVAILABLE
                        return link.exchange(opcode, bytes)
                    }
                }
            val app = IntakeMain(Runtime(null), SimpleMeterRegistry())
            assertEquals(if (failAt > 256) 0 else 1, app.probe(probe))
            assertEquals(minOf(failAt, 256) + 1, link.calls.size)
            assertEquals(-1, link.calls.last())
        }
    }

    @Test
    fun rejectsInjectedArgumentsAndMissingDeployments() {
        val runtime = Runtime(null)
        val meters = SimpleMeterRegistry()
        val app = IntakeMain(runtime, meters)
        assertEquals(1, app.probe(null))
        assertEquals(1, app.consume(null))
        assertEquals(1, app.run("kafka:unknown"))
        assertEquals(1, app.run("--preview", "extra"))
        assertTrue(runtime.actions.isEmpty())
        assertEquals(1, app.run())
        assertEquals(0, app.run("--verify-gol"))
        assertEquals(1, app.consume(NativeAcquisitionTest.Binding()))
        val denied = NativeAcquisitionTest.Binding()
        denied.status = Channel.UNAVAILABLE
        assertEquals(1, app.consume(denied))
        assertEquals(listOf(-1), denied.calls.takeLast(1))
        val operation = meters.get("galadril.intake.operation.duration").tag("galadril.intake.operation", "binding")
        assertEquals(1L, operation.tag("galadril.intake.outcome", "retry").summary().count())
    }

    @Test
    fun synchronousServiceClosesTheLaneBeforeRuntimeAndBinding() {
        for (missing in listOf(false, true)) {
            DefaultCamelContext().use { context ->
                val clients = KafkaLaneTest.Fixture(context)
                val broken =
                    object : KafkaEndpoint("kafka:bronze-output", clients.component) {
                        override fun createProducer(): Producer? = null
                    }
                assertNull(context.addEndpoint("kafka:bronze-ingress", clients.input))
                assertNull(context.addEndpoint("kafka:bronze-output", if (missing) broken else clients.output))
                context.addRoutes(PreviewRoute())
                context.start()
                val runtime = Runtime(context)
                val app = IntakeMain(runtime, SimpleMeterRegistry())
                val binding = NativeAcquisitionTest.Binding()
                if (missing) {
                    assertEquals(1, app.consume(binding))
                    assertTrue(clients.events.isEmpty())
                } else {
                    runtime.onWait = { checkSupervisor(clients) }
                    assertEquals(7, app.consume(binding))
                    assertEquals(listOf("start", "wait", "stop"), runtime.actions)
                    assertEquals(listOf("connect", "listen", "stop", "close"), clients.events)
                    assertEquals(0, app.run("--preview"))
                }
                assertEquals(listOf(Channel.CONFIG, -1), binding.calls)
            }
        }
    }

    private fun checkSupervisor(clients: KafkaLaneTest.Fixture) {
        val application =
            object : Application(true) {
                override fun getName(): String = "intake-test"

                override fun doStart(args: Array<String>) {
                    try {
                        assertNotNull(clients.receive(null, null).exception)
                    } finally {
                        ApplicationLifecycleManager.exit(0)
                    }
                }

                override fun doStop() = Unit
            }
        val exits = mutableListOf<Int>()
        ApplicationLifecycleManager.run(application, null, { code, error ->
            assertNull(error)
            exits += code
        })
        assertEquals(listOf(1), exits)
    }
}

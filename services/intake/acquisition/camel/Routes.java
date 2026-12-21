package galadril.acquisition;

import galadril.telemetry.CamelTrace;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.CancellationException;
import org.apache.camel.CamelContext;
import org.apache.camel.Exchange;
import org.apache.camel.ProducerTemplate;
import org.apache.camel.builder.RouteBuilder;
import org.apache.camel.model.Model;
import org.apache.camel.spi.RouteController;
import org.jetbrains.annotations.NotNull;

/**
 * Reconciles a single tenant worker's leased sources on a dedicated, already started Camel context.
 * The deployment owns isolation and the Gateway owns authorization. Routes have no scheduler or
 * external consumers. Each invocation requires a new live lease checked by the supervisor.
 */
public final class Routes implements AutoCloseable {
    private static final int CAPACITY = 32;
    private static final String TEMPLATE = "galadril-acquire";
    private static final String READER = "galadril-reader";
    private static final String FETCH = "galadril-fetch";
    private static final String BRIDGE = "galadril-bridge";
    private static final String SLOT = "galadril-slot-";

    private final CamelContext context;
    private final Reader reader;
    private final Model model;
    private final RouteController controller;
    private final Map<String, Binding> bindings = new HashMap<>();
    private final ThreadLocal<Call> current = new ThreadLocal<>();
    private ProducerTemplate producer;
    private boolean closed;

    /** Never retain the lease token, observation or job in the route cache. */
    private record Binding(int slot, long version, String connection, String selection,
                           String driver, int limit, String family) {
        Binding(int slot, Job job) {
            this(slot, job.version(), job.connection(), job.selection(), job.driver(), job.maxBytes(), job.family());
        }

        String route() {
            return SLOT + slot;
        }
    }

    /** Only this opaque capability crosses Camel. A copy, replay or asynchronous hop fails closed. */
    private static final class Marker {}

    private static final class Call {
        private final Job job;
        private final Marker marker = new Marker();
        private boolean consumed;
        private Observation result;
        private RuntimeException unexpected;
        private IOException outcome;

        Call(Job job) {
            this.job = job;
        }

        Observation checked() throws IOException {
            if (unexpected != null) {
                throw unexpected;
            }
            if (outcome != null) {
                throw outcome;
            }
            if (result == null || result.size() > job.maxBytes()) {
                throw new Rejected();
            }
            return result;
        }
    }

    /**
     * Installs code-owned templates and the private sink Kamelet. No catalog URI, YAML, expression,
     * source identifier or credential is interpreted by Camel.
     *
     * @throws IllegalStateException if the worker must discard the context
     */
    public Routes(@NotNull CamelContext context, @NotNull Reader reader) {
        this.context = Objects.requireNonNull(context);
        this.reader = Objects.requireNonNull(reader);
        this.model = context.getCamelContextExtension().getContextPlugin(Model.class);
        this.controller = context.getRouteController();
        if (!context.isStarted() || model == null || model.getRouteTemplateDefinition(TEMPLATE) != null
                || model.getRouteTemplateDefinition(READER) != null
                || context.getRoute(BRIDGE) != null || context.getRoute(FETCH) != null) {
            throw new IllegalStateException("unavailable acquisition context");
        }
        try {
            context.addRoutes(new RouteBuilder() {
                @Override
                public void configure() {
                    errorHandler(noErrorHandler());
                    routeTemplate(READER).from("kamelet:source").process(Routes.this::read);
                    routeTemplate(TEMPLATE).templateParameter("slot")
                            .from("direct:galadril-slot-{{slot}}")
                            .to("direct:galadril-bridge?block=false");
                }
            });
            context.addRoutes(new RouteBuilder() {
                @Override
                public void configure() {
                    errorHandler(noErrorHandler());
                    from("direct:galadril-bridge").routeId(BRIDGE)
                            .to("kamelet:galadril-reader/galadril-fetch?block=false");
                }
            });
            start(FETCH);
            start(BRIDGE);
            producer = context.createProducerTemplate(CAPACITY);
        } catch (Exception failure) {
            close();
            throw fenced(failure);
        }
    }

    private void read(Exchange exchange) {
        var call = current.get();
        if (call == null || call.consumed || call.marker != exchange.getMessage().getBody()) {
            throw new IllegalStateException("unbound acquisition");
        }
        call.consumed = true;
        try {
            call.result = reader.read(call.job);
        } catch (Absent absent) {
            call.outcome = new Absent();
        } catch (Rejected denied) {
            call.outcome = new Rejected();
        } catch (IOException failure) {
            call.outcome = unavailable(failure);
        } catch (CancellationException cancelled) {
            call.unexpected = cancelled;
        } catch (RuntimeException failure) {
            call.unexpected = new IllegalStateException("unexpected reader failure");
        }
    }

    /**
     * Executes at most one synchronous read. New revisions retire the prior route before dispatch.
     * A lease refresh does not reconfigure a source. No source transport is retained by Camel.
     *
     * @throws Absent if no item was available
     * @throws Rejected if the observation violated its read contract
     * @throws IOException for an unavailable route, invalid binding or failed read
     */
    public synchronized @NotNull Observation acquire(@NotNull Job job) throws IOException {
        available();
        if (job.token().isEmpty()) {
            throw new IOException("invalid acquisition");
        }
        var binding = reconcile(job);
        try (var trace = CamelTrace.acquisition(context)) {
            try {
                var observation = dispatch(binding, job);
                trace.complete();
                return observation;
            } catch (Absent empty) {
                trace.complete();
                throw empty;
            } catch (Rejected rejected) {
                trace.finish(false, CamelTrace.Failure.INVALID_RESULT);
                throw rejected;
            } catch (IOException unavailable) {
                trace.finish(false, CamelTrace.Failure.UNAVAILABLE);
                throw unavailable;
            }
        }
    }

    private Observation dispatch(Binding binding, Job job) throws IOException {
        var call = new Call(job);
        current.set(call);
        try {
            producer.sendBody("direct:" + binding.route() + "?block=false", call.marker);
        } catch (RuntimeException failure) {
            throw unavailable(failure);
        } finally {
            current.remove();
        }
        return call.checked();
    }

    private Binding reconcile(Job job) throws IOException {
        var binding = reserve(job);
        try {
            start(FETCH);
            start(BRIDGE);
        } catch (Exception failure) {
            throw fenced(failure);
        }

        try {
            if (context.getRoute(binding.route()) == null) {
                context.addRouteFromTemplate(binding.route(), TEMPLATE,
                        Map.of("slot", Integer.toString(binding.slot())));
            }
            start(binding.route());
            return binding;
        } catch (Exception failure) {
            // Keep the new generation reserved so a failed materialization cannot revive its predecessor.
            discard(binding);
            throw unavailable(failure);
        }
    }

    private Binding reserve(Job job) throws IOException {
        var previous = bindings.get(job.id());
        if (previous != null && previous.version() >= job.version()) {
            if (!previous.equals(new Binding(previous.slot(), job))) {
                throw new IOException("stale acquisition");
            }
            return previous;
        }
        remove(job.id());
        var binding = new Binding(freeSlot(), job);
        bindings.put(job.id(), binding);
        return binding;
    }

    private int freeSlot() throws IOException {
        boolean[] reserved = new boolean[CAPACITY];
        for (var binding : bindings.values()) {
            reserved[binding.slot()] = true;
        }
        for (int i = 0; i < CAPACITY; i++) {
            if (!reserved[i] && context.getRoute(SLOT + i) == null && model.getRouteDefinition(SLOT + i) == null) {
                return i;
            }
        }
        throw new IOException("no acquisition capacity");
    }

    private void start(String id) throws Exception {
        var status = controller.getRouteStatus(id);
        if (status != null && status.isStopped()) {
            controller.startRoute(id);
        }
        var ready = controller.getRouteStatus(id);
        if (ready == null || !ready.isStarted()) {
            throw new IOException("inactive acquisition");
        }
    }

    private void available() throws IOException {
        if (closed || current.get() != null) {
            throw new IOException("inactive acquisition");
        }
    }

    /** Retires a source after its synchronous read. The Gateway fences old leases across removal. */
    public synchronized void remove(@NotNull String id) throws IOException {
        available();
        var binding = bindings.get(id);
        if (binding != null) {
            discard(binding);
            bindings.remove(id);
        }
    }

    private void discard(Binding binding) {
        try {
            retire(binding.route());
        } catch (Exception failure) {
            closed = true;
            throw fenced(failure);
        }
    }

    private void retire(String id) throws Exception {
        if (context.getRoute(id) != null) {
            controller.stopRoute(id);
            if (!context.removeRoute(id)) {
                throw new IOException("route retirement failed");
            }
        }
        var definition = model.getRouteDefinition(id);
        if (definition != null) {
            model.removeRouteDefinition(definition);
        }
    }

    private static IOException unavailable(Exception failure) {
        if (failure instanceof CancellationException cancelled) {
            throw cancelled;
        }
        if (failure instanceof InterruptedException) {
            Thread.currentThread().interrupt();
        }
        return new IOException("acquisition unavailable");
    }

    private static IllegalStateException fenced(Exception failure) {
        return new IllegalStateException("discard acquisition context", unavailable(failure));
    }

    /**
     * Retires dynamic consumers before their shared Kamelet. The caller still owns the context.
     * @throws IllegalStateException when teardown is uncertain and the context must be discarded
     */
    @Override
    public synchronized void close() {
        if (current.get() != null) {
            throw new IllegalStateException("active acquisition");
        }
        if (closed) {
            return;
        }
        closed = true;
        try {
            if (producer != null) {
                producer.stop();
            }
            for (var binding : bindings.values()) {
                retire(binding.route());
            }
            bindings.clear();
            retire(BRIDGE);
            retire(FETCH);
            model.removeRouteTemplateDefinitions(TEMPLATE);
            model.removeRouteTemplateDefinitions(READER);
        } catch (Exception failure) {
            throw fenced(failure);
        }
    }
}

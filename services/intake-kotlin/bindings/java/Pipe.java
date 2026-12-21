package galadril.bindings;

import java.io.IOException;
import java.io.InterruptedIOException;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** A single blocking worker permits timed cancellation of both pipe reads and writes. */
final class Pipe implements Channel {
    private static final long DEADLINE_MS = 330_000;
    private static final long PROBE_MS = 5_000;
    private static final Map<String, Set<String>> ALLOWED = Map.of(
            "GALADRIL_INGESTION_GATEWAY_URL", Set.of("http://gateway:8081", "http://127.0.0.1:8081"),
            "GALADRIL_INGESTION_KEY_FILE", Set.of("/run/ingestion-secrets/intake-key"),
            "INTAKE_BOOTSTRAP_PATH", Set.of("/connectors.yaml", "/e2e/connectors.yaml",
                    "/etc/galadril/connectors.yaml"),
            "OTEL_EXPORTER_OTLP_ENDPOINT", Set.of("http://otel-collector:4317",
                    "http://otel-collector.observability.svc.cluster.local:4317"),
            "OTEL_EXPORTER_OTLP_PROTOCOL", Set.of("grpc"));
    private final Process child;
    private final boolean probe;
    private final long timeoutMillis;
    private final ThreadPoolExecutor worker = new ThreadPoolExecutor(
            1, 1, 0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(1),
            Thread.ofPlatform().daemon().name("intake-binding").factory());
    private Future<Reply> current;
    private boolean closed;

    static Channel launch(boolean probe) throws IOException {
        var builder = new ProcessBuilder("./intake-bindings");
        if (probe) {
            builder.command("./intake-bindings", "--probe");
            builder.environment().clear();
        } else {
            restrict(builder.environment());
        }
        builder.redirectError(ProcessBuilder.Redirect.DISCARD);
        return new Pipe(builder.start(), probe, probe ? PROBE_MS : DEADLINE_MS);
    }

    static void restrict(Map<String, String> environment) throws IOException {
        var deployment = Deployment.accept(environment);
        environment.keySet().retainAll(ALLOWED.keySet());
        for (var entry : environment.entrySet()) {
            if (!ALLOWED.get(entry.getKey()).contains(entry.getValue())) {
                throw new IOException("Unsupported binding environment");
            }
        }
        environment.put("DEPLOYMENT_ENVIRONMENT", deployment.environment());
        environment.put("HOSTNAME", deployment.instance());
        // The shared subscriber applies this filter before building either
        // spans or log records. Transport instrumentation can include S3 keys.
        environment.put("RUST_LOG", "off,intake_bindings=info,galadril_ingestion_bronze=warn");
        environment.put("AWS_EC2_METADATA_DISABLED", "true");
    }

    Pipe(Process child, boolean probe, long timeoutMillis) {
        this.child = child;
        this.probe = probe;
        this.timeoutMillis = timeoutMillis;
    }

    @Override public Reply exchange(int op, byte[] payload) throws IOException {
        boolean complete = false;
        try {
            Future<Reply> request;
            synchronized (this) {
                if (closed || current != null) throw new IOException("Binding unavailable");
                byte[] owned = Frames.ownRequest(probe, op, payload);
                request = worker.submit(() -> Frames.exchange(child, op, owned));
                current = request;
            }
            Reply reply = request.get(timeoutMillis, TimeUnit.MILLISECONDS);
            synchronized (this) {
                if (closed) throw new IOException("Binding closed");
                current = null;
                complete = true;
            }
            return reply;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new InterruptedIOException("Binding interrupted");
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof Error error) throw error;
            throw new IOException("Binding protocol failure");
        } catch (TimeoutException | CancellationException failed) {
            throw new IOException("Binding exchange aborted");
        } finally {
            if (!complete) close();
        }
    }

    private boolean drain() throws InterruptedException {
        // Even closing a pipe can block in flush. Keep that work off the supervisor.
        var exiting = worker.submit(() -> {
            child.getOutputStream().close();
            return child.waitFor(2, TimeUnit.SECONDS);
        });
        try {
            return exiting.get(3, TimeUnit.SECONDS);
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof Error error) throw error;
            return false;
        } catch (TimeoutException expired) {
            return false;
        }
    }

    private void kill() {
        // Process.destroyForcibly can also synchronously close the streams. Signal
        // the process directly without contending for a blocked writer's lock.
        try {
            // A concurrent exit may already have won. waitFor confirms either case.
            child.toHandle().destroyForcibly();
        } catch (UnsupportedOperationException unsupported) {
            child.destroyForcibly();
        }
    }

    @Override public void close() {
        boolean idle;
        synchronized (this) {
            if (closed) return;
            closed = true;
            idle = current == null;
            if (!idle) current.cancel(true);
        }
        boolean restoreInterrupt = Thread.interrupted();
        boolean stopped = false;
        try {
            try {
                stopped = idle && drain();
            } catch (InterruptedException interrupted) {
                restoreInterrupt = true;
            } finally {
                worker.shutdownNow();
                if (!stopped) kill();
            }
            if (!child.waitFor(2, TimeUnit.SECONDS) || !worker.awaitTermination(2, TimeUnit.SECONDS)) {
                throw new IllegalStateException("Binding did not terminate");
            }
            if (stopped && child.exitValue() != 0) {
                throw new IllegalStateException("Binding failed during shutdown");
            }
        } catch (InterruptedException interrupted) {
            restoreInterrupt = true;
        } finally {
            if (restoreInterrupt) Thread.currentThread().interrupt();
        }
    }
}

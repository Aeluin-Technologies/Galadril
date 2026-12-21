package galadril.acquisition;

import io.quarkus.runtime.ImageMode;
import java.io.IOException;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CancellationException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.LongSupplier;
import org.jetbrains.annotations.NotNull;

/**
 * Adapter for a single tenant and workload identity. The deployment isolates the process and pins
 * egress. The supervisor supplies only current Gateway jobs to the synchronous reader.
 */
public final class Worker implements Workload {
    private final Leases control;
    private final Runnable shutdown;
    private volatile Profiles profiles;

    Worker(Profiles profiles, Control gateway, LongSupplier clock, Runnable shutdown) {
        this.profiles = profiles;
        this.control = new Leases(gateway, clock);
        this.shutdown = shutdown;
    }

    /** One supervisor polls serially. Only its current leased assignment can enter a driver. */
    private static final class Leases implements Control {
        private static final long WINDOW = TimeUnit.SECONDS.toNanos(45);
        private sealed interface State permits Permit, Attempt, Captured {
            Job job();
        }
        private record Permit(Job job, long started) implements State {}
        private record Attempt(Job job) implements State {}
        private record Captured(Job job, Observation sample) implements State {}

        private final AtomicReference<State> current = new AtomicReference<>();
        private final Control gateway;
        private final LongSupplier clock;

        Leases(Control gateway, LongSupplier clock) {
            this.gateway = gateway;
            this.clock = clock;
        }

        @Override public List<Job> poll() throws IOException {
            current.set(null);
            long started = clock.getAsLong();
            List<Job> jobs = gateway.poll();
            for (Job job : jobs) {
                if (!job.token().isEmpty()) {
                    current.set(new Permit(job, started));
                    break;
                }
            }
            return jobs;
        }

        Attempt consume(Job job) throws Rejected {
            State state = current.get();
            // The object issued by this poll is the local capability. Equal fields from
            // a different worker, probe or earlier session do not grant a read.
            if (!(state instanceof Permit permit) || permit.job() != job) throw new Rejected();
            var attempt = new Attempt(job);
            if (!current.compareAndSet(permit, attempt)) throw new Rejected();
            long age = clock.getAsLong() - permit.started();
            if (age < 0 || age >= WINDOW) throw new Rejected();
            return attempt;
        }

        void captured(Attempt attempt, Observation sample) throws Rejected {
            Job job = attempt.job();
            if (!current.compareAndSet(attempt, new Captured(job, job.probe() ? null : sample))) {
                throw new Rejected();
            }
        }

        @Override public void finish(Job job, String outcome, Observation result) throws IOException {
            State state = current.getAndSet(null);
            if (state == null || state.job() != job) throw new Rejected();
            if ("success".equals(outcome)) {
                if (!(state instanceof Captured captured) || captured.sample() != result) throw new Rejected();
            } else if (result != null) {
                throw new Rejected();
            }
            gateway.finish(job, outcome, result);
        }
    }

    /**
     * Open the operator's read-only acquisition mount. Caller owns the session until shutdown.
     * @throws IOException on invalid credentials, inconsistent generations or initialization failure
     */
    public static @NotNull Worker open() throws IOException {
        return open(Path.of("/run/acquisition"));
    }

    static Worker open(Path root) throws IOException {
        try {
            Path generation = Profiles.generation(root);
            Profiles profiles = Profiles.load(generation);
            if (ImageMode.current().isNativeImage()) profiles.requireNativeReaders();
            byte[] key = Profiles.key(generation);
            try {
                var gateway = new GatewayControl(profiles.gateway(), profiles.worker(), key);
                return new Worker(profiles, gateway, System::nanoTime, gateway::close);
            } finally {
                Arrays.fill(key, (byte) 0);
            }
        } catch (IOException | RuntimeException unavailable) {
            throw new IOException("worker unavailable");
        }
    }

    /** Poll and settle serially. A new poll invalidates the previous read permit even on failure. */
    @Override public @NotNull List<Job> poll() throws IOException {
        return control.poll();
    }

    /** Settle once. A successful capture must return this session's exact immutable sample. */
    @Override public void finish(Job job, String outcome, Observation result) throws IOException {
        control.finish(job, outcome, result);
    }

    /**
     * Read only the mounted selection bound to this leased job. Never settle or retry here.
     * @throws IOException for denied assignments, absent or rejected items and unavailable sources
     */
    @Override public @NotNull Observation read(@NotNull Job job) throws IOException {
        Profiles current = profiles;
        if (current == null) throw new Rejected();
        try {
            var route = current.resolve(job);
            var attempt = control.consume(job);
            Observation item = acquire(route, job);
            verify(job, route.endpoint(), item);
            if (profiles == null) throw new Rejected();
            control.captured(attempt, item);
            return item;
        } catch (Rejected denied) {
            throw new Rejected();
        } catch (Absent missing) {
            throw new Absent();
        } catch (CancellationException cancelled) {
            throw new CancellationException();
        } catch (IOException unavailable) {
            throw new IOException("acquisition unavailable");
        } catch (RuntimeException unexpected) {
            throw new IllegalStateException("acquisition failure");
        }
    }

    static void verify(Job job, Endpoint endpoint, Observation item) throws Rejected {
        if (item.size() > job.maxBytes()) throw new Rejected();
        String secret = endpoint.credential();
        if (endpoint.driver().equals("sftp")) {
            var access = SftpAccess.parse(secret);
            if (access == null) throw new Rejected();
            secret = access.password();
        }
        byte[] content = item.content();
        try {
            if (contains(content, secret) || contains(content, job.token())) {
                throw new Rejected();
            }
        } finally {
            Arrays.fill(content, (byte) 0);
        }
    }

    private static Observation acquire(Profiles.Route route, Job job) throws IOException {
        var endpoint = route.endpoint();
        return switch (route.adapter()) {
            case WEB -> Web.read(job, endpoint);
            case BROKER, MQTT -> Broker.read(job, endpoint);
            case STORAGE -> Storage.read(job, endpoint);
            case INDUSTRIAL -> Industrial.read(job, endpoint);
            case EDGE -> Edge.read(job, endpoint);
            case EARTH -> Earth.read(job, endpoint);
            case TRANSPORT -> Transport.read(job, endpoint);
            case FINANCE -> Finance.read(job, endpoint);
            case PLUGIN -> Samples.of(job, Web.get(job, endpoint));
        };
    }

    // KMP keeps scanning linear even for repetitive hostile input. Credentials and lease tokens
    // are ASCII by construction. Do not materialize the untrusted payload as a String.
    private static boolean contains(byte[] bytes, String secret) {
        if (secret.isEmpty() || bytes.length < secret.length()) return false;
        int[] prefix = new int[secret.length()];
        int matched = 0;
        for (int i = 1; i < secret.length(); i++) {
            while (matched > 0 && secret.charAt(i) != secret.charAt(matched)) matched = prefix[matched - 1];
            if (secret.charAt(i) == secret.charAt(matched)) matched++;
            prefix[i] = matched;
        }
        matched = 0;
        for (byte next : bytes) {
            while (matched > 0 && next != secret.charAt(matched)) matched = prefix[matched - 1];
            if (next == secret.charAt(matched) && ++matched == secret.length()) return true;
        }
        return false;
    }

    /** Release the mounted profiles and erase the client key. Safe to repeat. */
    @Override public void close() {
        profiles = null;
        control.current.set(null);
        shutdown.run();
    }
}

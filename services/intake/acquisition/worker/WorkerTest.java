package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

/** The real worker and HTTP reader use ephemeral files and one private loopback endpoint. */
public final class WorkerTest {
    private static final String PROFILE = """
            {"worker":"worker","gateway":"http://127.0.0.1:8081","profiles":[
            {"connection":"local","selection":"item","driver":"%s","host":"127.0.0.1",
             "port":%d,"path":"/feed","timeoutMillis":2000,"username":"",
             "credential":"private-canary","maxBytes":1024}]}""";

    private static void verify(boolean valid) {
        if (!valid) throw new AssertionError("worker contract");
    }

    private static void reject(Worker worker, Job job) throws IOException {
        try {
            worker.read(job);
            throw new AssertionError("invalid dispatch");
        } catch (Rejected denied) {
            verify(denied.getCause() == null && "rejected".equals(denied.getMessage()));
        }
    }

    private static final class Gateway implements Control {
        private final AtomicLong clock = new AtomicLong(Long.MAX_VALUE - 500);
        private final Job job;
        private boolean fail;
        private boolean settled;

        Gateway(Job job) { this.job = job; }

        @Override public List<Job> poll() throws IOException {
            clock.addAndGet(5_000_000_000L);
            if (fail) throw new IOException("test disconnect");
            return List.of(job);
        }

        @Override public void finish(Job lease, String outcome, Observation result) {
            verify(job.equals(lease) && "retry".equals(outcome) && result == null);
            settled = true;
        }
    }

    private static void stale(Worker worker, Gateway gateway) throws IOException {
        Job job = gateway.job;
        Control control = worker;
        verify(control.poll().equals(List.of(job)));
        gateway.clock.addAndGet(40_000_000_000L);
        reject(worker, job);
        control.poll();
        reject(worker, new Job(job.id(), 2, job.connection(), job.selection(), job.driver(),
                job.token(), job.probe(), job.maxBytes(), job.family()));
        control.poll();
        control.finish(job, "retry", null);
        verify(gateway.settled);
        reject(worker, job);
        control.poll();
        gateway.fail = true;
        try {
            control.poll();
            throw new AssertionError("expected poll failure");
        } catch (IOException expected) {
            reject(worker, job);
        }
        gateway.fail = false;
    }

    private static void exercise(String name, String family) throws IOException {
        var count = new AtomicInteger();
        var body = new AtomicReference<>("approved");
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext("/feed", request -> {
            try (request) {
                count.incrementAndGet();
                verify("Bearer private-canary".equals(request.getRequestHeaders().getFirst("Authorization")));
                byte[] data = body.get().getBytes(StandardCharsets.UTF_8);
                request.sendResponseHeaders(200, data.length);
                request.getResponseBody().write(data);
            }
        });
        server.start();
        try {
            Path root = Files.createTempDirectory(Path.of(System.getenv("TEST_TMPDIR")), "mount");
            String profile = PROFILE.formatted(name, server.getAddress().getPort());
            Path config = Files.writeString(root.resolve("profile.json"), profile);
            Path key = Files.write(root.resolve("worker-key"), new byte[32]);
            Files.setPosixFilePermissions(config, PosixFilePermissions.fromString("r--r-----"));
            Files.setPosixFilePermissions(key, PosixFilePermissions.fromString("r--------"));
            var job = new Job("id", 1, "local", "item", name, "a".repeat(64), false, 1024, family);
            try (var mounted = Worker.open(root)) {
                reject(mounted, job);
            }
            var gateway = new Gateway(job);
            Worker worker = new Worker(Profiles.load(root), gateway, gateway.clock::get, () -> {});
            try (worker) {
                verify(worker instanceof Control);
                reject(worker, new Job("id", 1, "local", "item", name, "", true, 1024, family));
                reject(worker, new Job("id", 1, "local", "item", name, job.token(), true, 1025, family));
                reject(worker, new Job("id", 1, "local", "item", name, job.token(), true, 1024, "finance"));
                reject(worker, job);
                stale(worker, gateway);
                verify(count.get() == 0);
                worker.poll();
                gateway.clock.addAndGet(39_999_999_999L);
                verify(Arrays.equals(worker.read(job).content(), body.get().getBytes(StandardCharsets.UTF_8)));
                reject(worker, job);
                body.set("prefix private-canary suffix");
                worker.poll();
                reject(worker, job);
                body.set("token " + job.token());
                worker.poll();
                reject(worker, job);
                verify(count.get() == 3);
            }
            worker.close();
            reject(worker, job);
            verify(count.get() == 3);
            Files.delete(key);
            try {
                Worker.open(root).close();
                throw new AssertionError("missing key accepted");
            } catch (IOException expected) {
                verify(expected.getCause() == null && !expected.getMessage().contains("worker-key"));
            }
        } finally {
            server.stop(0);
        }
    }

    private static void credentials() throws IOException {
        var hostKey = java.util.Base64.getEncoder().encodeToString(Arrays.copyOf(
                java.util.Base64.getDecoder().decode("AAAAC3NzaC1lZDI1NTE5AAAAIA=="), 51));
        var endpoint = new Endpoint("sftp", "10.0.0.8", 22, "/feed", 100, "reader", hostKey + ":ababac");
        var job = new Job("id", 1, "local", "item", "sftp", "a".repeat(64), false, 1024);
        for (String text : new String[]{"ababac", "ababababac", "prefix ababac suffix"}) {
            try {
                Worker.verify(job, endpoint, Samples.of(job, text.getBytes(StandardCharsets.UTF_8)));
                throw new AssertionError("exposed SFTP password");
            } catch (Rejected denied) {
                verify(denied.getCause() == null);
            }
        }
        Worker.verify(job, endpoint, Samples.of(job, "abababab".getBytes(StandardCharsets.UTF_8)));
    }

    private static void refuseFinish(Worker worker, Job job, Observation sample) throws IOException {
        try {
            worker.finish(job, "success", sample);
            throw new AssertionError("unbound receipt");
        } catch (Rejected denied) {
            verify(denied.getCause() == null);
        }
    }

    private static final class Tenant implements Control {
        // Even colliding aliases, tokens and bytes in disjoint deployments confer no local authority.
        final Job job;
        int receipts;
        boolean loseReply;

        Tenant(boolean probe) {
            job = new Job("id", 1, "local", "item", "http", "b".repeat(64), probe, 1024);
        }

        @Override public List<Job> poll() { return List.of(job); }
        @Override public void finish(Job lease, String outcome, Observation result) throws IOException {
            verify(lease == job && "success".equals(outcome) && (result == null) == lease.probe());
            receipts++;
            if (loseReply) throw new IOException("lost reply");
        }
    }

    private static Worker isolated(Tenant tenant, int port, String credential) throws IOException {
        String config = PROFILE.formatted("http", port).replace("private-canary", credential);
        return new Worker(Profiles.parse(config.getBytes(StandardCharsets.UTF_8)), tenant,
                System::nanoTime, () -> {});
    }

    /** Disjoint sessions reuse a selection name on one origin without sharing credentials or captures. */
    private static void isolation() throws IOException {
        var first = new Tenant(false);
        var second = new Tenant(false);
        var expected = new AtomicReference<>("first-canary");
        var reads = new AtomicInteger();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext("/feed", request -> {
            try (request) {
                var headers = request.getRequestHeaders();
                verify(headers.get("Authorization").equals(List.of("Bearer " + expected.get())));
                verify(headers.getFirst("Cookie") == null && headers.getFirst("x-acquisition-proof") == null);
                reads.incrementAndGet();
                request.getResponseHeaders().add("Set-Cookie", "session=private-canary");
                request.sendResponseHeaders(200, 1);
                request.getResponseBody().write(42);
            }
        });
        server.start();
        int port = server.getAddress().getPort();
        try (var a = isolated(first, port, "first-canary"); var b = isolated(second, port, "second-canary")) {
            a.poll();
            reject(a, second.job);
            verify(reads.get() == 0);
            a.poll();
            var one = a.read(first.job);
            b.poll();
            refuseFinish(b, second.job, one);
            b.poll();
            expected.set("second-canary");
            var two = b.read(second.job);
            verify(one.identity().equals(two.identity()) && reads.get() == 2);
            refuseFinish(b, second.job, one);
            refuseFinish(b, second.job, two);
            a.finish(first.job, "success", one);
            refuseFinish(a, first.job, one);
            verify(first.receipts == 1 && second.receipts == 0);
            probe(port);
        } finally {
            server.stop(0);
        }
    }

    private static void probe(int port) throws IOException {
        var tenant = new Tenant(true);
        try (var worker = isolated(tenant, port, "second-canary")) {
            var job = tenant.job;
            worker.poll();
            refuseFinish(worker, job, null);
            worker.poll();
            refuseFinish(worker, job, worker.read(job));
            worker.poll();
            worker.read(job);
            tenant.loseReply = true;
            try {
                worker.finish(job, "success", null);
                throw new AssertionError("reply expected to be lost");
            } catch (IOException expected) {
                verify(tenant.receipts == 1);
            }
            refuseFinish(worker, job, null);
            verify(tenant.receipts == 1);
        }
    }

    public static void main(String[] args) throws IOException {
        exercise("plugin", "plugin");
        exercise("http", "infrastructure");
        credentials();
        isolation();
    }
}

package galadril.acquisition;

import java.io.IOException;
import java.util.Random;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicInteger;
import org.apache.camel.impl.DefaultCamelContext;

/** Exercises the installed templates on a real Camel context with no network or data provider. */
public final class RoutesTest {
    private static final String SLOT = "galadril-slot-0";

    private RoutesTest() {}

    private static Job job(String id, long generation, String selection) {
        return new Job(id, generation, "account", selection, "file", "b".repeat(64), false, 16);
    }

    private static void check(boolean condition) {
        if (!condition) {
            throw new AssertionError("acquisition invariant violated");
        }
    }

    @FunctionalInterface
    private interface Operation {
        void run() throws IOException;
    }

    private static void rejected(Operation operation) {
        try {
            operation.run();
            throw new AssertionError("unapproved dispatch");
        } catch (IOException expected) {
            check(expected.getCause() == null && !expected.getMessage().contains("private"));
        }
    }

    private static void generations(DefaultCamelContext context, Routes routes, AtomicInteger calls)
            throws IOException {
        var random = new Random(1217);
        long latest = 2;
        int expected = calls.get();
        routes.acquire(job("private", latest, "one"));
        expected++;
        int endpointLimit = context.getEndpoints().size();
        for (int i = 0; i < 128; i++) {
            long version = latest + random.nextInt(3) - 1;
            var candidate = job("private", version, "one");
            if (version < latest) {
                rejected(() -> routes.acquire(candidate));
            } else {
                latest = version;
                routes.acquire(candidate);
                expected++;
            }
            check(calls.get() == expected);
            check(context.getEndpoints().size() <= endpointLimit);
        }
    }

    private static void outcomes(DefaultCamelContext context) throws Exception {
        try (var routes = new Routes(context, request -> {
            if (request.selection().equals("empty")) {
                throw new Absent();
            }
            throw new Rejected();
        })) {
            try {
                routes.acquire(job("x", 1, "empty"));
                throw new AssertionError("missing observation accepted");
            } catch (Absent expected) {
                check(expected.getCause() == null);
            }
            try {
                routes.acquire(job("x", 2, "denied"));
                throw new AssertionError("denial lost");
            } catch (Rejected expected) {
                check(expected.getCause() == null);
            }
        }
    }

    /** Equal source IDs in separate worker contexts can never reuse the other reader or route cache. */
    private static void tenantCaches(DefaultCamelContext first) throws Exception {
        try (var second = new DefaultCamelContext()) {
            second.start();
            var original = job("private", 1, "one");
            var peer = job("private", 1, "two");
            var reads = new AtomicInteger();
            try (var left = new Routes(first, request -> {
                    check(request == original);
                    reads.incrementAndGet();
                    return new Observation("a".repeat(64), new byte[]{1});
                });
                var right = new Routes(second, request -> {
                    check(request == peer);
                    reads.incrementAndGet();
                    return new Observation("b".repeat(64), new byte[]{2});
                })) {
                check(left.acquire(original).content()[0] == 1);
                check(right.acquire(peer).content()[0] == 2);
                check(first.getRoute(SLOT) != second.getRoute(SLOT));
                for (var substituted : new Job[]{
                        peer,
                        new Job("private", 1, "another", "one", "file", original.token(), false, 16),
                        new Job("private", 1, "account", "one", "http", original.token(), false, 16),
                        new Job("private", 1, "account", "one", "file", original.token(), false, 17),
                        new Job("private", 1, "account", "one", "file", original.token(), false, 16, "plugin")}) {
                    rejected(() -> left.acquire(substituted));
                }
                check(reads.get() == 2);
                left.remove("private");
                check(first.getRoute(SLOT) == null && second.getRoute(SLOT) != null);
                check(right.acquire(peer).content()[0] == 2 && reads.get() == 3);
            }
        }
    }

    private static void recover(DefaultCamelContext context, Routes routes, Job job) throws Exception {
        var controller = context.getRouteController();
        controller.stopRoute("galadril-fetch");
        controller.stopRoute("galadril-bridge");
        routes.acquire(job);
        check(controller.getRouteStatus("galadril-fetch").isStarted());
        check(controller.getRouteStatus("galadril-bridge").isStarted());
        controller.stopRoute(SLOT);
        check(context.removeRoute(SLOT));
        routes.acquire(job);
        check(controller.getRouteStatus(SLOT).isStarted());
    }

    private static void cancellation(DefaultCamelContext context) throws Exception {
        var job = job("private", 1, "one");
        var calls = new AtomicInteger();
        var routes = new Routes(context, request -> {
            if (calls.incrementAndGet() == 1) {
                throw new CancellationException();
            }
            return new Observation("a".repeat(64), new byte[1]);
        });
        try (routes) {
            try {
                routes.acquire(job);
                throw new AssertionError("cancellation lost");
            } catch (CancellationException expected) {
                check(calls.get() == 1);
            }
            routes.acquire(job);
            check(calls.get() == 2);
        }
        rejected(() -> routes.acquire(job));
    }

    /** Verify generation fences, lifecycle, quota recovery, isolation and failure handling. */
    public static void main(String[] args) throws Exception {
        try (var context = new DefaultCamelContext()) {
            context.start();
            var calls = new AtomicInteger();
            Reader reader = job -> {
                calls.incrementAndGet();
                if (job.selection().equals("fail")) {
                    throw new IOException("private-location");
                }
                int size = job.selection().equals("large") ? 17 : 1;
                return new Observation("a".repeat(64), new byte[size]);
            };
            var job = job("private", 1, "one");
            try (var routes = new Routes(context, reader)) {
                rejected(() -> routes.acquire(new Job("private", 1, "account", "one", "file", "", false, 16)));
                check(calls.get() == 0);
                check(routes.acquire(job).content().length == 1);
                var first = context.getRoute(SLOT);
                check(first != null && context.getRoute("galadril-fetch") != null);
                routes.acquire(job);
                check(context.getRoute(SLOT) == first);
                rejected(() -> routes.acquire(job("private", 1, "changed")));
                routes.acquire(job("private", 2, "two"));
                check(context.getRoute(SLOT) != first);
                rejected(() -> routes.acquire(job));
                check(calls.get() == 3);
                context.getRouteController().stopRoute(SLOT);
                routes.acquire(job("private", 2, "two"));
                check(context.getRouteController().getRouteStatus(SLOT).isStarted());
                routes.remove("private");
                routes.remove("private");
                check(context.getRoute(SLOT) == null);
                rejected(() -> routes.acquire(job("other", 1, "fail")));
                rejected(() -> routes.acquire(job("other", 2, "large")));
                routes.remove("other");
                check(calls.get() == 6);
                for (int i = 0; i < 32; i++) {
                    routes.acquire(job("s" + i, 1, "one"));
                }
                rejected(() -> routes.acquire(job("overflow", 1, "one")));
                routes.remove("s0");
                routes.acquire(job("overflow", 1, "one"));
                check(calls.get() == 39);
                for (var route : context.getRoutes()) {
                    check(!route.getEndpoint().getEndpointUri().contains("private"));
                }
            }
            check(context.getRoutes().isEmpty());
            try (var routes = new Routes(context, reader)) {
                routes.acquire(job);
                check(calls.get() == 40);
                recover(context, routes, job);
                generations(context, routes, calls);
            }
            cancellation(context);
            outcomes(context);
            tenantCaches(context);
        }
    }
}

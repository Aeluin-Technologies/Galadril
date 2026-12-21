package galadril.acquisition;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.Flow;

/** Exercise flow cancellation before buffering any fragment over quota. */
public final class WebTest {
    private static final class Feed implements Flow.Subscription {
        private boolean cancelled;
        private long requested;

        @Override public void request(long amount) { requested += amount; }
        @Override public void cancel() { cancelled = true; }
    }

    private static void require(boolean valid) {
        if (!valid) throw new AssertionError("web contract");
    }

    public static void main(String[] args) throws Exception {
        checkProfiles();
        for (int limit = 1; limit <= 256; limit++) {
            var feed = new Feed();
            var body = new Body(limit);
            body.onSubscribe(feed);
            body.onNext(List.of(ByteBuffer.allocate(limit - 1), ByteBuffer.wrap(new byte[] {1})));
            body.onComplete();
            byte[] expected = new byte[limit];
            expected[limit - 1] = 1;
            require(Arrays.equals(expected, body.getBody().toCompletableFuture().join()));
            require(!feed.cancelled && feed.requested == 2);

            feed = new Feed();
            body = new Body(limit);
            body.onSubscribe(feed);
            body.onNext(List.of(ByteBuffer.allocate(limit), ByteBuffer.allocate(1)));
            body.onComplete();
            require(feed.cancelled && feed.requested == 1);
            require(body.getBody().toCompletableFuture().isCompletedExceptionally());
        }
    }

    private static void rejected(Job job, Endpoint endpoint) throws IOException {
        try {
            Web.get(job, endpoint);
            throw new AssertionError("invalid assignment");
        } catch (Rejected expected) {
            require(expected.getCause() == null);
        }
    }

    private static void checkProfiles() throws IOException {
        var job = new Job("id", 1, "id", "item", "http", "a".repeat(64), false, 32);
        var desired = new Job("id", 1, "id", "item", "http", "", false, 32);
        for (String host : List.of("example.org", "10.1.2.3", "172.20.1.1", "192.168.10.11")) {
            var endpoint = new Endpoint("http", host, 9443, "/new/item", 500, "", "canary");
            require(Web.destination(endpoint, false).toString().equals("https://" + host + ":9443/new/item"));
            require(Web.destination(endpoint, true).toString().equals("wss://" + host + ":9443/new/item"));
            rejected(desired, endpoint);
            rejected(job, new Endpoint("rest", host, 9443, "/", 500, "", ""));
            rejected(job, new Endpoint("http", host, 9443, "/", 500, "user", "canary"));
            rejected(job, new Endpoint("http", host, 9443, "/", 500, "", "canary:token"));
        }
    }
}

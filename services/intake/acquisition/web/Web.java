package galadril.acquisition;

import java.io.IOException;
import java.net.ProxySelector;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.WebSocket;
import java.time.Duration;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;

/** One authorized GET or one server-pushed message from an exact operator-supplied destination. */
public final class Web {
    private static final Set<String> GET = Set.of("http", "rest", "openapi");
    private static final Pattern BEARER = Pattern.compile("[a-zA-Z0-9._~+/-]+=*");

    private Web() {}

    /** Acquire bytes without discovery, redirects, subscriptions or user-supplied request options. */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (GET.contains(job.driver())) return Samples.of(job, get(job, endpoint));
        if (!job.driver().equals("websocket")) throw new Rejected();
        return Samples.of(job, fetch(job, endpoint, true));
    }

    /** Fetch the fixed representation for a driver. Its adapter must validate the bytes before capture. */
    public static byte[] get(Job job, Endpoint endpoint) throws IOException {
        return fetch(job, endpoint, false);
    }

    static URI destination(Endpoint endpoint, boolean stream) {
        String scheme = stream ? "ws" : "http";
        if (!endpoint.host().equals("127.0.0.1")) scheme += "s";
        return URI.create(scheme + "://" + endpoint.host() + ":" + endpoint.port() + endpoint.path());
    }

    private static byte[] fetch(Job job, Endpoint endpoint, boolean stream) throws IOException {
        String credential = endpoint.credential();
        if (!job.driver().equals(endpoint.driver()) || job.token().isEmpty() || !endpoint.username().isEmpty()
                || (!credential.isEmpty() && !BEARER.matcher(credential).matches())) throw new Rejected();
        Duration timeout = Duration.ofMillis(endpoint.timeoutMillis());
        long deadline = System.nanoTime() + timeout.toNanos();
        HttpClient client = HttpClient.newBuilder().connectTimeout(timeout).proxy(HttpClient.Builder.NO_PROXY)
                .followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1).build();
        try {
            URI uri = destination(endpoint, stream);
            if (stream) {
                WebSocket.Builder builder = client.newWebSocketBuilder().connectTimeout(timeout);
                if (!credential.isEmpty()) builder.header("Authorization", "Bearer " + credential);
                var snapshot = new Snapshot(job.maxBytes());
                WebSocket socket = await(builder.buildAsync(uri, snapshot), deadline);
                try {
                    return await(snapshot.result(), deadline);
                } finally {
                    socket.abort();
                }
            }
            var builder = HttpRequest.newBuilder(uri).timeout(timeout).GET();
            if (!credential.isEmpty()) builder.header("Authorization", "Bearer " + credential);
            var response = client.sendAsync(builder.build(), info -> Body.select(info, job.maxBytes()));
            return await(response, deadline).body();
        } catch (RuntimeException failed) {
            throw new IOException("web unavailable");
        } finally {
            client.shutdownNow();
        }
    }

    private static <T> T await(CompletableFuture<T> task, long deadline) throws IOException {
        try {
            return task.get(deadline - System.nanoTime(), TimeUnit.NANOSECONDS);
        } catch (InterruptedException stopped) {
            task.cancel(true);
            Thread.currentThread().interrupt();
            throw new IOException("interrupted");
        } catch (TimeoutException expired) {
            task.cancel(true);
            throw new IOException("deadline");
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof Rejected) throw new Rejected();
            if (failed.getCause() instanceof Absent) throw new Absent();
            throw new IOException("web unavailable");
        }
    }
}

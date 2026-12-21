package galadril.acquisition;

import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * Workload client for one operator-provisioned Gateway. Every reply binds to a
 * unique authenticated request. A failed operation never implies settlement.
 */
public final class GatewayControl implements Control, AutoCloseable {
    private static final String VERSION = "galadril.acquisition.v1";
    private static final String POLL = "/internal/acquisition/poll";
    private static final String FINISH = "/internal/acquisition/finish";
    private static final String PROOF = "x-acquisition-proof";
    private static final HexFormat HEX = HexFormat.of();
    private static final Duration DEADLINE = Duration.ofSeconds(15);

    private final HttpClient client;
    private final SecureRandom random = new SecureRandom();
    private final URI gateway;
    private final String worker;
    private final String replica;
    private final byte[] key;
    private boolean closed;

    /**
     * Copies the 32-byte workload key. Only the literal IPv4 loopback test peer may omit TLS.
     * @throws IOException if the operator profile is invalid
     */
    public GatewayControl(String gateway, String worker, byte[] key) throws IOException {
        this.gateway = endpoint(gateway);
        if (!worker.matches("[a-z][a-z0-9_-]{0,62}") || key.length != 32) throw failure();
        this.worker = worker;
        this.replica = "r" + randomHex(16);
        this.client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(4))
                .proxy(HttpClient.Builder.NO_PROXY).followRedirects(HttpClient.Redirect.NEVER)
                .version(HttpClient.Version.HTTP_1_1).build();
        this.key = key.clone();
    }

    private static URI endpoint(String value) throws IOException {
        try {
            var uri = new URI(value);
            String host = uri.getHost();
            if (host == null || host.contains("%") || uri.getPort() < 1 || uri.getPort() > 65535
                    || !value.equals(uri.getScheme() + "://" + host + ":" + uri.getPort())
                    || !("https".equals(uri.getScheme())
                    || ("http".equals(uri.getScheme()) && "127.0.0.1".equals(host)))) {
                throw failure();
            }
            return uri;
        } catch (URISyntaxException malformed) {
            throw failure();
        }
    }

    @Override public List<Job> poll() throws IOException {
        return Assignments.read(exchange(POLL, "-", new byte[0], 65_536));
    }

    @Override public void finish(Job job, String outcome, Observation result) throws IOException {
        String receipt = Assignments.receipt(job, outcome, result);
        exchange(FINISH, receipt, result == null ? new byte[0] : result.content(), 0);
    }

    private byte[] exchange(String path, String receipt, byte[] body, int limit) throws IOException {
        String time = Long.toString(Instant.now().getEpochSecond());
        String nonce = randomHex(32);
        try {
            String proof = HEX.formatHex(sign("POST", path, worker, replica, time, nonce, receipt, hash(body)));
            var request = HttpRequest.newBuilder(gateway.resolve(path)).timeout(DEADLINE)
                    .header("x-acquisition-worker", worker).header("x-acquisition-replica", replica)
                    .header("x-acquisition-time", time).header("x-acquisition-nonce", nonce)
                    .header("x-acquisition-receipt", receipt).header(PROOF, proof)
                    .POST(HttpRequest.BodyPublishers.ofByteArray(body)).build();
            var response = send(request, limit);
            String tag = response.headers().firstValue(PROOF).orElseThrow(GatewayControl::failure);
            byte[] expected = sign("200", proof, hash(response.body()));
            if (!tag.matches("[0-9a-f]{64}") || !MessageDigest.isEqual(expected, HEX.parseHex(tag))) throw failure();
            return response.body();
        } catch (GeneralSecurityException | RuntimeException error) {
            throw failure();
        }
    }

    private HttpResponse<byte[]> send(HttpRequest request, int limit) throws IOException {
        var pending = client.sendAsync(request, info -> new Reply(info, limit));
        try {
            return pending.get(DEADLINE.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
            throw failure();
        } catch (ExecutionException | TimeoutException error) {
            throw failure();
        } finally {
            if (!pending.isDone()) pending.cancel(true);
        }
    }

    private static String hash(byte[] bytes) throws GeneralSecurityException {
        return HEX.formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }

    private String randomHex(int length) {
        byte[] bytes = new byte[length];
        random.nextBytes(bytes);
        return HEX.formatHex(bytes);
    }

    private synchronized byte[] sign(String... fields) throws GeneralSecurityException, IOException {
        if (closed) throw failure();
        var mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        String canonical = VERSION + "\n" + String.join("\n", fields);
        return mac.doFinal(canonical.getBytes(StandardCharsets.US_ASCII));
    }

    private static IOException failure() {
        return new IOException("unconfirmed acquisition operation");
    }

    /** Stop outstanding requests and erase the private key copy. */
    @Override public synchronized void close() {
        closed = true;
        Arrays.fill(key, (byte) 0);
        client.shutdownNow();
    }
}

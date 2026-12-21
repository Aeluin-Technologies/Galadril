package galadril.acquisition;

import java.util.Random;

/** Property checks at the boundary between the Gateway, worker and operator profiles. */
public final class ApiTest {
    private static final String TOKEN = "0123456789abcdef".repeat(4);

    private ApiTest() {}

    private static void invalid(Runnable operation) {
        try {
            operation.run();
            throw new AssertionError("invalid input accepted");
        } catch (IllegalArgumentException expected) {
            if (expected.getMessage().contains(TOKEN)) {
                throw new AssertionError("lease disclosed");
            }
        }
    }

    private static Job assignment(String id, long revision, String token, int limit) {
        return new Job(id, revision, "account", "entry", "file", token, false, limit);
    }

    /** Exercise the closed alphabets, allocation bounds and copy semantics. */
    public static void main(String[] args) {
        var random = new Random(50);
        for (int i = 0; i < 256; i++) {
            var id = "a".repeat(1 + random.nextInt(63));
            int bound = 1 + random.nextInt(8_388_608);
            var job = assignment(id, 1, TOKEN, bound);
            if (!job.toString().equals("Job[redacted]") || !job.family().equals("infrastructure")) {
                throw new AssertionError("assignment contract");
            }
            invalid(() -> assignment(id + ":", 1, TOKEN, bound));
            invalid(() -> assignment(id, 0, TOKEN, bound));
            invalid(() -> assignment(id, 1, TOKEN.substring(1), bound));
            invalid(() -> assignment(id, 1, TOKEN, -bound));
            invalid(() -> assignment(id, 1, TOKEN, bound + 8_388_608));

            byte[] data = new byte[1 + random.nextInt(128)];
            random.nextBytes(data);
            byte first = data[0];
            var observation = new Observation(TOKEN, data);
            data[0]++;
            observation.content()[0]++;
            if (observation.content()[0] != first || observation.size() != data.length
                    || !observation.toString().equals("Observation[redacted]")) {
                throw new AssertionError("snapshot contract");
            }
        }
        invalid(() -> new Observation(TOKEN, new byte[0]));
        invalid(() -> new Observation(TOKEN + "0", new byte[1]));
        invalid(() -> assignment("a".repeat(64), 1, TOKEN, 16));
        invalid(() -> new Job("x", 1, "x", "x", "file", TOKEN, true, 16, "user"));
    }
}

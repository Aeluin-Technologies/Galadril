package galadril.acquisition;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;

/** Byte-accurate broker snapshots without a group subscription or offset advancement. */
public final class RedpandaTest {
    private static Observation sample(int partition, int size, boolean probe) throws Exception {
        return Broker.read(new Job("sample", 1, "profile", "one", "kafka", "a".repeat(64), probe, size),
                new Endpoint("kafka", "127.0.0.1", 9092, "/snapshot/" + partition, 5000, "", ""));
    }

    /** Probe and acquisition must see the same last visible record. */
    public static void main(String[] args) throws Exception {
        var probe = sample(0, 4096, true);
        var seen = sample(0, 4096, false);
        byte[] latest = ("newest" + " ".repeat(2048)).getBytes(StandardCharsets.UTF_8);
        if (!Arrays.equals(seen.content(), latest)
                || !seen.identity().equals(probe.identity())) {
            throw new AssertionError("snapshot mismatch");
        }
        try {
            sample(0, latest.length - 1, false);
            throw new AssertionError("oversized snapshot accepted");
        } catch (Rejected expected) {
            // Kafka's first batch can exceed the requested fetch limit.
        }
        try {
            sample(1, 64, false);
            throw new AssertionError("empty partition returned content");
        } catch (Absent expected) {
            // No records exist on partition 1.
        }
        try (var maps = Files.lines(Path.of("/proc/self/maps"))) {
            if (maps.noneMatch(line -> line.contains("/run/intake-runtime/") && line.contains("snappy"))) {
                throw new AssertionError("Snappy never loaded from private runtime directory");
            }
        }
        System.out.println("Kafka Snappy read-only snapshot, replay, quota and empty partition passed");
    }
}

package galadril.acquisition;

import java.util.regex.Pattern;
import org.jetbrains.annotations.NotNull;

/**
 * Stable source-item digest and a snapshot of the exact captured bytes. Readers must enforce
 * the assignment's byte limit while fetching the item, before allocating this snapshot.
 */
public record Observation(@NotNull String identity, byte @NotNull [] content) {
    private static final Pattern DIGEST = Pattern.compile("[0-9a-f]{64}");

    /** Reject malformed digests and empty items. Retains no mutable caller-owned data. */
    public Observation {
        if (!DIGEST.matcher(identity).matches() || content.length == 0) {
            throw new IllegalArgumentException("invalid acquisition observation");
        }
        content = content.clone();
    }

    /** Return an independent copy. */
    @Override
    public byte @NotNull [] content() {
        return content.clone();
    }

    /** Check quotas without creating another payload copy. */
    public int size() {
        return content.length;
    }

    @Override
    public String toString() {
        return "Observation[redacted]";
    }
}

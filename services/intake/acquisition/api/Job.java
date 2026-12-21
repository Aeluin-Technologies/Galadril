package galadril.acquisition;

import java.util.Set;
import java.util.regex.Pattern;
import org.jetbrains.annotations.NotNull;

/**
 * Immutable worker assignment. Empty tokens describe desired state only. The Gateway owns the
 * authority and lifetime of every nonempty token. Never export fields as telemetry attributes.
 */
public record Job(
        @NotNull String id,
        long version,
        @NotNull String connection,
        @NotNull String selection,
        @NotNull String driver,
        @NotNull String token,
        boolean probe,
        int maxBytes,
        @NotNull String family) {
    private static final Set<String> FAMILIES = Set.of(
            "infrastructure", "industrial", "edge", "earth", "transport", "finance", "plugin");
    private static final Pattern NAME = Pattern.compile("[a-z][a-z0-9_-]{0,62}");
    private static final Pattern LEASE = Pattern.compile("[0-9a-f]{64}");

    /** Reject malformed assignments before resolving any operator-owned profile. */
    public Job {
        if (!NAME.matcher(id).matches() || !NAME.matcher(connection).matches()
                || !NAME.matcher(selection).matches() || !NAME.matcher(driver).matches()
                || !FAMILIES.contains(family) || version < 1 || maxBytes < 1 || maxBytes > 8_388_608
                || (!token.isEmpty() && !LEASE.matcher(token).matches())) {
            throw new IllegalArgumentException("invalid acquisition assignment");
        }
    }

    /** Defaults the operational classification to infrastructure. */
    public Job(@NotNull String id, long version, @NotNull String connection, @NotNull String selection,
            @NotNull String driver, @NotNull String token, boolean probe, int maxBytes) {
        this(id, version, connection, selection, driver, token, probe, maxBytes, "infrastructure");
    }

    @Override
    public String toString() {
        return "Job[redacted]";
    }
}

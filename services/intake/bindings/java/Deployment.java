package galadril.bindings;

import java.io.IOException;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Shared workload identity. Accept only the operator's deployment stage and a single DNS label. */
public record Deployment(String environment, String instance) {
    private static final Pattern INSTANCE = Pattern.compile("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?");
    private static final Set<String> STAGES = Set.of("development", "test", "staging", "production");

    /** Rejects arbitrary labels before forwarding any resource attributes to either SDK. */
    public static Deployment accept(Map<String, String> source) throws IOException {
        var stage = source.getOrDefault("DEPLOYMENT_ENVIRONMENT", "development");
        var host = source.getOrDefault("HOSTNAME", "unknown-host");
        if (!STAGES.contains(stage) || !INSTANCE.matcher(host).matches()) {
            throw new IOException("Unsupported workload identity");
        }
        return new Deployment(stage, host);
    }
}

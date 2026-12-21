package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.regex.Pattern;

/** Lease-scoped broker snapshots. The same read-only operation serves probes and captures. */
public final class Broker {
    private static final Pattern FIELD = Pattern.compile("[!-9;-~]+:[\\t -~]*");
    private static final Pattern FOLD = Pattern.compile("[ \\t][\\t -~]*");

    private Broker() {}

    /**
     * Read one snapshot using only the deployment's profile. The caller owns authorization
     * and durable settlement. This reader cannot acknowledge an upstream message.
     *
     * @throws Absent if the bounded window has no value
     * @throws Rejected if the selection, credential mode or observation is invalid
     * @throws IOException if the source cannot be read within the operation budget
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (job.token().isEmpty() || !job.driver().equals(endpoint.driver())) throw new Rejected();
        return switch (endpoint.driver()) {
            case "kafka" -> KafkaSnapshot.read(job, endpoint);
            case "paho-mqtt5" -> MqttSnapshot.read(job, endpoint);
            case "mail" -> mail(job, endpoint);
            default -> throw new Rejected();
        };
    }

    /** Check bounded Internet message header framing. The MIME body remains opaque. */
    private static Observation mail(Job job, Endpoint endpoint) throws IOException {
        byte[] raw = Web.get(job, endpoint);
        var prefix = new String(raw, 0, Math.min(raw.length, 65536), StandardCharsets.US_ASCII);
        int boundary = prefix.indexOf("\r\n\r\n");
        if (boundary < 1) throw new Rejected();
        boolean first = true;
        for (String line : prefix.substring(0, boundary).split("\r\n", -1)) {
            if (line.length() > 998 || (!FIELD.matcher(line).matches() && (first || !FOLD.matcher(line).matches()))) {
                throw new Rejected();
            }
            first = false;
        }
        return Samples.of(job, raw);
    }
}

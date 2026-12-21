package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Set;
import java.util.regex.Pattern;

/** Read-only metadata projections. No payload field acts as a destination or authority. */
public final class Edge {
    private static final int LIMIT = 65536;
    private static final Pattern SHA256 = Pattern.compile("[0-9a-f]{64}");
    private static final Set<String> RTSP = Set.of("rtspSource", "rtspSession", "rtspsSession");
    private static final Set<String> IMAGES = Set.of("image/jpeg", "image/png", "image/webp");

    private Edge() {}

    /**
     * Fetch one snapshot from the authorized endpoint. MediaMTX credentials must be restricted
     * to the selected path on a read-only proxy. Raw captures stay in object storage.
     *
     * @throws Absent if the selected stream is offline or the upstream has no item
     * @throws Rejected if the selection, metadata or quota is invalid
     * @throws IOException if the bounded transfer fails
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (!job.driver().equals(endpoint.driver()) || job.token().isEmpty()) throw new Rejected();
        switch (job.driver()) {
            case "rtsp", "mediamtx" -> {
                if (!endpoint.path().equals("/v3/paths/get/" + job.selection())) throw new Rejected();
            }
            case "ringil", "camera" -> { /* Operator-defined metadata export. */ }
            default -> throw new Rejected();
        }
        Job bounded = new Job(job.id(), job.version(), job.connection(), job.selection(), job.driver(),
                job.token(), job.probe(), Math.min(LIMIT, job.maxBytes()), job.family());
        return Samples.of(bounded, project(bounded, Web.get(bounded, endpoint)));
    }

    static byte[] project(Job job, byte[] input) throws IOException {
        if (input.length > LIMIT || input.length > job.maxBytes()) throw new Rejected();
        JsonNode node = Document.json(input);
        if (!job.selection().equals(node.path("name").textValue())) throw new Rejected();
        ObjectNode result = JsonNodeFactory.instance.objectNode();
        result.put("name", job.selection());
        result.put("driver", job.driver());
        switch (job.driver()) {
            case "rtsp", "mediamtx" -> stream(node, result, job.driver().equals("rtsp"));
            case "camera" -> image(node, result);
            case "ringil" -> report(node, result);
            default -> throw new Rejected();
        }
        return result.toString().getBytes(StandardCharsets.UTF_8);
    }

    private static void stream(JsonNode node, ObjectNode result, boolean rtsp) throws IOException {
        if (!flag(node, "online")) throw new Absent();
        if (rtsp && !RTSP.contains(text(node.path("source"), "type"))) throw new Rejected();
        String start = text(node, "onlineTime");
        try {
            Instant time = Instant.parse(start);
            if (time.isBefore(Instant.EPOCH)) throw new Rejected();
            result.put("onlineTime", time.toString());
        } catch (DateTimeParseException invalid) {
            throw new Rejected();
        }
        result.put("inboundBytes", number(node, "inboundBytes", 0, Long.MAX_VALUE));
    }

    private static void image(JsonNode node, ObjectNode result) throws Rejected {
        String media = text(node, "media_type");
        if (node.size() != 5 || !IMAGES.contains(media)) throw new Rejected();
        result.put("media_type", media);
        result.put("sha256", digest(node, "sha256"));
        result.put("bytes", number(node, "bytes", 1, Long.MAX_VALUE));
        result.put("captured", number(node, "captured", 1, Long.MAX_VALUE));
    }

    private static void report(JsonNode node, ObjectNode result) throws Rejected {
        if (node.size() != 8) throw new Rejected();
        result.put("report", digest(node, "report"));
        result.put("assignment", digest(node, "assignment"));
        result.put("captured", number(node, "captured", 1, Long.MAX_VALUE));
        result.put("timestamp_ns", number(node, "timestamp_ns", 1, Long.MAX_VALUE));
        result.put("observation", number(node, "observation", Integer.MIN_VALUE, Integer.MAX_VALUE));
        result.put("score", number(node, "score", Integer.MIN_VALUE, Integer.MAX_VALUE));
        result.put("event", flag(node, "event"));
    }

    private static String text(JsonNode node, String key) throws Rejected {
        String value = node.path(key).textValue();
        if (value == null || value.length() > 64) throw new Rejected();
        return value;
    }

    private static String digest(JsonNode node, String key) throws Rejected {
        String value = text(node, key);
        if (!SHA256.matcher(value).matches()) throw new Rejected();
        return value;
    }

    private static boolean flag(JsonNode node, String key) throws Rejected {
        JsonNode value = node.path(key);
        if (!value.isBoolean()) throw new Rejected();
        return value.booleanValue();
    }

    private static long number(JsonNode node, String key, long min, long max) throws Rejected {
        JsonNode value = node.path(key);
        if (!value.isIntegralNumber() || !value.canConvertToLong()) throw new Rejected();
        long number = value.longValue();
        if (number < min || number > max) throw new Rejected();
        return number;
    }
}

package galadril.acquisition;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Closed JSON protocol. No reflective DTO construction or type coercion. */
final class Assignments {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final Set<String> OUTCOMES = Set.of("success", "retry", "rejected", "error", "absent");

    private Assignments() {}

    static String receipt(Job job, String outcome, Observation result) throws IOException {
        boolean capture = "success".equals(outcome) && !job.probe();
        if (job.token().isEmpty() || !OUTCOMES.contains(outcome)
                || capture != (result != null) || (result != null && result.size() > job.maxBytes())) {
            throw invalid();
        }
        var details = JSON.createObjectNode()
                .put("id", job.id()).put("version", job.version())
                .put("token", job.token()).put("outcome", outcome);
        if (result == null) details.putNull("identity");
        else details.put("identity", result.identity());
        return Base64.getUrlEncoder().withoutPadding().encodeToString(JSON.writeValueAsBytes(details));
    }

    static List<Job> read(byte[] json) throws IOException {
        try {
            JsonNode root = JSON.readTree(json);
            if (!root.isArray() || root.size() > 32) throw invalid();
            var jobs = new ArrayList<Job>(root.size());
            var ids = new HashSet<String>();
            boolean leased = false;
            for (JsonNode node : root) {
                Job job = assignment(node);
                if (!ids.add(job.id())) throw invalid();
                if (!job.token().isEmpty()) {
                    if (leased) throw invalid();
                    leased = true;
                }
                jobs.add(job);
            }
            return List.copyOf(jobs);
        } catch (IOException | IllegalArgumentException malformed) {
            throw invalid();
        }
    }

    private static Job assignment(JsonNode node) throws IOException {
        var version = node.path("version");
        var limit = node.path("maxBytes");
        var probe = node.path("probe");
        if (!node.isObject() || node.size() != 9 || !version.isIntegralNumber() || !version.canConvertToLong()
                || !limit.isIntegralNumber() || !limit.canConvertToInt() || !probe.isBoolean()) throw invalid();
        String token = text(node, "token");
        if (probe.booleanValue() && token.isEmpty()) throw invalid();
        return new Job(text(node, "id"), version.longValue(), text(node, "connection"),
                text(node, "selection"), text(node, "driver"), token, probe.booleanValue(),
                limit.intValue(), text(node, "family"));
    }

    private static String text(JsonNode node, String field) throws IOException {
        JsonNode value = node.path(field);
        if (!value.isTextual()) throw invalid();
        return value.textValue();
    }

    private static IOException invalid() {
        return new IOException("invalid acquisition message");
    }
}

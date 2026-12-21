package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.util.Map;

/** Exact collector schema for one named, signed 32-bit process measurement. */
final class IndustrialSnapshot {
    static final int LIMIT = 1024;

    private IndustrialSnapshot() {}

    private static final Map<String, String> OPERATIONS = Map.of(
            "modbus", "read-input-register",
            "opcua", "read-value-good",
            "plc4x", "read-ok",
            "coap", "get-content");

    static boolean supports(String driver) {
        return OPERATIONS.containsKey(driver);
    }

    static void validate(Job job, byte[] bytes) throws IOException {
        if (!supports(job.driver()) || bytes.length > Math.min(LIMIT, job.maxBytes())) throw new Rejected();
        JsonNode frame = Document.json(bytes);
        if (!frame.isObject() || frame.size() != 5
                || !job.driver().equals(frame.path("driver").textValue())
                || !OPERATIONS.get(job.driver()).equals(frame.path("operation").textValue())
                || !job.selection().equals(frame.path("channel").textValue())) throw new Rejected();

        var sequence = frame.path("sequence");
        var value = frame.path("value");
        if (!sequence.isIntegralNumber() || !sequence.canConvertToLong() || sequence.longValue() < 0
                || !value.isIntegralNumber() || !value.canConvertToInt()) throw new Rejected();
        if (job.driver().equals("modbus") && (value.intValue() < 0 || value.intValue() > 65535)) {
            throw new Rejected();
        }
    }
}

package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;

/** Synthetic collector fixtures. No request goes to an industrial network. */
public final class SnapshotTest {
    private SnapshotTest() {}

    public static void main(String[] args) throws IOException {
        var operations = Map.of("modbus", "read-input-register", "coap", "get-content",
                "opcua", "read-value-good", "plc4x", "read-ok");
        for (var entry : operations.entrySet()) {
            String driver = entry.getKey();
            String frame = "{\"driver\":\"" + driver + "\",\"operation\":\"" + entry.getValue()
                    + "\",\"channel\":\"temperature\",\"sequence\":1,\"value\":65535}";
            check(driver, frame, true);
            check(driver, frame.replace("65535", "0"), true);
            check(driver, frame.replace("65535", "-1"), !driver.equals("modbus"));
            check(driver, frame.replace("65535", "65536"), !driver.equals("modbus"));
            check(driver, frame.replace("65535", "1.5"), false);
            check(driver, frame.replace("65535", "2147483648"), false);
            check(driver, frame.replace("temperature", "foreign"), false);
            check(driver, frame.replace(driver, "tcp"), false);
            check(driver, frame.replace(entry.getValue(), "write"), false);
            check(driver, frame.replace(":1,", ":-1,"), false);
            check(driver, frame.replace(":1,", ":1,\"sequence\":2,"), false);
            check(driver, frame.replace("65535", "65535,\"endpoint\":\"other\""), false);
            check(driver, frame + "{}", false);
            check(driver, "[]", false);
        }
    }

    private static void check(String driver, String frame, boolean valid) throws IOException {
        var job = new Job("sample", 1, "station", "temperature", driver, "a".repeat(64),
                false, 1024, "industrial");
        try {
            IndustrialSnapshot.validate(job, frame.getBytes(StandardCharsets.UTF_8));
            if (!valid) throw new AssertionError("Invalid sample accepted");
        } catch (Rejected denied) {
            if (valid) throw denied;
        }
    }
}

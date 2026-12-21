package galadril.acquisition;

import java.util.List;

/** Reject invalid leases, paths and unsupported credential modes before connecting. */
public final class BrokerTest {
    private static void reject(Job job, String driver, String path, String username, String credential)
            throws Exception {
        var endpoint = new Endpoint(driver, "127.0.0.1", 9092, path, 1000, username, credential);
        try {
            Broker.read(job, endpoint);
            throw new AssertionError("invalid broker selection accepted");
        } catch (Rejected expected) {
            if (expected.getCause() != null || expected.toString().contains("canary")) {
                throw new AssertionError("diagnostic disclosed private data");
            }
        }
    }

    /** Test negative controls with no external service. */
    public static void main(String[] args) throws Exception {
        var job = new Job("sample", 1, "profile", "one", "kafka", "a".repeat(64), true, 64);
        for (String path : List.of("/", "/topic", "/topic/0/1", "/__consumer_offsets/0",
                "/topic/000", "/topic/-1", "/topic/2147483648", "/bad~topic/0")) {
            reject(job, "kafka", path, "", "");
        }
        var mqtt = new Job("sample", 1, "profile", "one", "paho-mqtt5", "a".repeat(64), true, 64);
        reject(mqtt, "paho-mqtt5", "/", "", "");
        reject(mqtt, "paho-mqtt5", "/station", "guest", "");
        reject(mqtt, "paho-mqtt5", "/station", "", "canary");
        reject(mqtt, "paho-mqtt5", "/station", "guest", "canary");
        reject(job, "mail", "/topic/0", "", "");
        reject(job, "kafka", "/topic/0", "test", "canary");
        reject(new Job("sample", 1, "profile", "one", "kafka", "", false, 64),
                "kafka", "/topic/0", "", "");
        System.out.println("broker selection, credential and lease controls passed");
    }
}

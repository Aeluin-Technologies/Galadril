package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/** An isolated HTTP simulator serves each restricted feed and exercises the real shared client. */
public final class FeedTest {
    private static final String SIRI = """
            <Siri xmlns="http://www.siri.org.uk/siri" version="2.0">
              <ServiceDelivery><ResponseTimestamp>2026-01-01T00:00:00Z</ResponseTimestamp>
                <VehicleMonitoringDelivery version="2.0">
                  <ResponseTimestamp>2026-01-01T00:00:00Z</ResponseTimestamp>
                </VehicleMonitoringDelivery>
              </ServiceDelivery>
            </Siri>
            """;
    private static final String DATEX = """
            <d2LogicalModel xmlns="http://datex2.eu/schema/2/2_0" modelBaseVersion="2.0">
              <exchange/>
              <payloadPublication><publicationTime>2026-01-01T00:00:00Z</publicationTime>
              </payloadPublication>
            </d2LogicalModel>
            """;
    private static final String ENERGY = """
            [{"date_heure":"2026-01-01T01:00:00+01:00","consommation":42001}]
            """;
    private static final String AIS = "MMSI,BaseDateTime,LAT,LON\r\n123456789,2026-01-01T00:00:00,45.0,-5.7\r\n";

    private FeedTest() {}

    public static void main(String[] args) throws IOException {
        var samples = Map.of("siri", utf8(SIRI), "datex2", utf8(DATEX), "rte", utf8(ENERGY),
                "ais", utf8(AIS), "gtfs", TransitTest.example(), "gtfs-rt", TransitTest.vehicle());
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 2);
        server.createContext("/", exchange -> {
            try (exchange) {
                String path = exchange.getRequestURI().getPath();
                byte[] body = samples.get(path.substring(1));
                if (!exchange.getRequestMethod().equals("GET") || body == null) {
                    exchange.sendResponseHeaders(403, -1);
                    return;
                }
                exchange.sendResponseHeaders(200, body.length);
                exchange.getResponseBody().write(body);
            }
        });
        server.start();
        try {
            for (var entry : samples.entrySet()) {
                String driver = entry.getKey();
                var endpoint = new Endpoint(driver, "127.0.0.1", server.getAddress().getPort(),
                        "/" + driver, 5000, "", "");
                var job = new Job("id", 1, "id", "item", driver, "a".repeat(64), false, 8192, "transport");
                Observation first = Transport.read(job, endpoint);
                if (!Arrays.equals(entry.getValue(), first.content())
                        || !first.identity().equals(Transport.read(job, endpoint).identity())) {
                    throw new AssertionError("payload changed");
                }
                invalid(driver, "not a feed");
            }
        } finally {
            server.stop(0);
        }
        invalid("http", ENERGY);
        invalid("siri", SIRI.replace("www.siri.org.uk", "untrusted.invalid"));
        invalid("siri", SIRI.replace("VehicleMonitoringDelivery", "ArbitraryDelivery"));
        invalid("siri", SIRI.replace("<VehicleMonitoringDelivery", "<Status>false</Status><VehicleMonitoringDelivery"));
        invalid("datex2", DATEX.replace("2_0", "3_0"));
        invalid("datex2", DATEX.replace("publicationTime", "fakeTime"));
        invalid("datex2", "<!DOCTYPE a [<!ENTITY x 'test'>]>" + DATEX);
        invalid("rte", ENERGY.replace("42001", "null"));
        invalid("rte", ENERGY.replace("+01:00", ""));
        invalid("rte", ENERGY.replace("42001", "-1"));
        invalid("rte", "[]");
        for (String latitude : List.of("90.1", "NaN", "1e2", "=1", "+0", "Infinity")) {
            invalid("ais", AIS.replace("45.0", latitude));
        }
        invalid("ais", AIS.replace("-5.7", "-181"));
        invalid("ais", AIS.replace("123456789", "1234"));
        invalid("ais", AIS + "\n");
        invalid("ais", AIS.replace("01-01", "02-31"));
    }

    private static byte[] utf8(String text) {
        return text.getBytes(StandardCharsets.UTF_8);
    }

    private static void invalid(String driver, String text) throws IOException {
        try {
            Transport.validate(driver, utf8(text));
            throw new AssertionError("malformed feed accepted for " + driver);
        } catch (Rejected expected) {
            if (expected.getCause() != null) throw new AssertionError("raw cause");
        }
    }
}

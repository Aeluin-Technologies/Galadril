package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.concurrent.atomic.AtomicInteger;

/** Synthetic geospatial fixtures. URLs in metadata are deliberately unreachable. */
public final class EarthTest {
    private static final String FEATURE = """
            {"type":"Feature","id":"scene-2","geometry":{"type":"Point","coordinates":[10,20]},
            "properties":{"datetime":"2024-02-29T04:30:00Z"}}
            """;
    private static final String STAC = FEATURE.replace("\"id\"", """
            "stac_version":"1.1.0","bbox":[10,20,10,20],"collection":"sentinel-2-l2a",
            "links":[{"rel":"collection","href":"https://catalog.invalid/collection"}],
            "assets":{"image":{"href":"s3://example/images/scene.tif"}},"id"
            """);
    private static final String EUMETSAT = FEATURE.replace("\"datetime\"", "\"identifier\":\"scene-2\",\"date\"");
    private static final String HEADER =
            "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_ti5,frp,daynight";
    private static final String ROW = "20,-10,320.3,0.5,0.4,2024-02-29,0407,N,VIIRS,n,2.0NRT,291.1,19.5,N";

    public static void main(String[] args) throws IOException {
        reject("copernicus", FEATURE);
        reject("stac", FEATURE);
        reject("eumetsat", FEATURE);
        reject("other", FEATURE);
        for (String driver : List.of("copernicus", "stac")) {
            accept(driver, STAC);
            accept(driver, collection(STAC));
            reject(driver, collection(STAC + "," + FEATURE));
            reject(driver, STAC.replace("2024", "2023"));
            reject(driver, STAC.replace("1.1.0", "2.0.0"));
            reject(driver, STAC.replace("10,20,10,20", "10,91,10,20"));
            reject(driver, STAC.replace("s3://example", "file:///etc"));
            reject(driver, STAC.replace("scene.tif", "scene.tif?key=private"));
            reject(driver, STAC.replace("https://", "https://user:pass@"));
            reject(driver, collection(STAC).replace("\"features\"", """
                    "links":[{"rel":"next","href":"https://catalog.invalid/list?key=private"}],"features"
                    """));
            reject(driver, STAC.replace("04:30:00", "24:00:00"));
            String range = STAC.replace("\"datetime\":", """
                    "datetime":null,"start_datetime":"2024-01-01T04:30:00Z","end_datetime":
                    """);
            accept(driver, range);
            reject(driver, range.replace("2024-01-01", "2024-03-01"));
        }
        accept("eumetsat", collection(EUMETSAT));
        reject("eumetsat", collection(EUMETSAT.replace("2024", "2023")));
        accept("geojson", FEATURE);
        reject("geojson", collection(FEATURE).replace("\"features\"", "\"crs\":{},\"features\""));
        reject("geojson", FEATURE.replace("\"id\"", "\"id\":1,\"id\""));
        reject("geojson", FEATURE.replace("10,20", "0,0,0,0"));
        reject("geojson", FEATURE.replace("10,20", "1e9999,20"));
        String polygon = FEATURE.replace("Point", "Polygon").replace("[10,20]", "[[[0,0],[1,1],[1,0],[0,0]]]");
        accept("geojson", polygon);
        accept("geojson", FEATURE.replace("Point", "MultiPoint").replace("[10,20]", "[[10,20,42]]"));
        accept("geojson", FEATURE.replace("Point", "MultiLineString")
                .replace("[10,20]", "[[[10,20],[30,40]]]"));
        reject("geojson", FEATURE.replace("Point", "LineString").replace("[10,20]", "[[10,20]]"));
        reject("geojson", FEATURE.replace("Point", "Unknown"));
        accept("geojson", polygon.replace("Polygon", "MultiPolygon")
                .replace("[[[", "[[[[").replace("]]]", "]]]]"));
        reject("geojson", polygon.replace("[0,0]]]", "[0,1]]]"));
        var generator = new Random(7801);
        for (int i = 0; i < 128; i++) {
            int lon = generator.nextInt(-180, 181);
            int lat = generator.nextInt(-90, 91);
            accept("geojson", FEATURE.replace("10,20", lon + "," + lat));
            reject("geojson", FEATURE.replace("10,20", (lon + 361) + "," + lat));
            reject("geojson", FEATURE.replace("10,20", lon + "," + (lat - 181)));
        }
        accept("firms", HEADER + "\r\n" + ROW + "\r\n");
        accept("firms", HEADER.replace("bright_ti4", "brightness").replace("bright_ti5", "bright_t31")
                + "\n" + ROW.replace("N,VIIRS,n", "T,MODIS,75"));
        reject("firms", HEADER.replace("confidence", "frp") + "\n" + ROW);
        for (String bad : List.of("bad", ROW + ",1", ROW.replace("20,-10", "91,-10"),
                ROW.replace("0407", "2400"), ROW.replace("2024", "2023"),
                ROW.replace("-10", "NaN"), ROW.replace("NRT", "=cmd"), ROW.replace("VIIRS", "x"))) {
            reject("firms", HEADER + "\n" + ROW + "\n" + bad);
        }
        absent("firms", HEADER);
        absent("stac", collection(""));
        simulate();
    }

    private static void simulate() throws IOException {
        var responses = Map.of("geojson", FEATURE, "eumetsat", collection(EUMETSAT),
                "stac", STAC, "copernicus", collection(STAC), "firms", HEADER + "\n" + ROW);
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 2);
        var requests = new AtomicInteger();
        server.createContext("/", exchange -> {
            try (exchange) {
                requests.incrementAndGet();
                if (!exchange.getRequestMethod().equals("GET") || exchange.getRequestURI().getQuery() != null
                        || exchange.getRequestHeaders().containsKey("Authorization")) {
                    exchange.sendResponseHeaders(403, -1);
                    return;
                }
                var name = exchange.getRequestURI().getPath().substring(1);
                byte[] body = responses.getOrDefault(name, "invalid").getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(200, body.length);
                exchange.getResponseBody().write(body);
            }
        });
        server.start();
        try {
            try {
                Earth.read(job("geojson", 512), new Endpoint("copernicus", "127.0.0.1",
                        server.getAddress().getPort(), "/copernicus", 5000, "", ""));
                throw new AssertionError("Mismatched profile trusted");
            } catch (Rejected mismatch) {
                if (requests.get() != 0) throw new AssertionError("Contacted mismatched profile");
            }
            for (var driver : responses.keySet()) {
                var endpoint = new Endpoint(driver, "127.0.0.1", server.getAddress().getPort(),
                        "/" + driver, 5000, "", "");
                byte[] expected = responses.get(driver).getBytes(StandardCharsets.UTF_8);
                Job job = job(driver, expected.length);
                var sample = Earth.read(job, endpoint);
                if (!Arrays.equals(expected, sample.content())
                        || !Earth.read(job, endpoint).identity().equals(sample.identity())) {
                    throw new AssertionError("Acquisition altered bytes or replay identity");
                }
                try {
                    Earth.read(job(driver, expected.length - 1), endpoint);
                    throw new AssertionError("Oversized acquisition");
                } catch (Rejected expectedLimit) {
                    // A partially read item must never reach capture.
                }
            }
            if (requests.get() != responses.size() * 3) throw new AssertionError("Unexpected requests");
        } finally {
            server.stop(0);
        }
    }

    private static Job job(String driver, int limit) {
        return new Job("sample", 1, "local", "snapshot", driver, "a".repeat(64), false, limit, "earth");
    }

    private static void absent(String driver, String body) throws IOException {
        try {
            accept(driver, body);
            throw new AssertionError("Empty feed accepted");
        } catch (Absent expected) {
            // A well-formed empty response does not imply a failed feed.
        }
    }

    private static String collection(String feature) {
        return "{\"type\":\"FeatureCollection\",\"features\":[" + feature + "]}";
    }

    private static void accept(String driver, String body) throws IOException {
        Earth.validate(driver, body.getBytes(StandardCharsets.UTF_8));
    }

    private static void reject(String driver, String body) {
        try {
            accept(driver, body);
            throw new AssertionError("Invalid metadata accepted by " + driver);
        } catch (IOException expected) {
            if (!(expected instanceof Rejected) || expected.getCause() != null
                    || !"rejected".equals(expected.getMessage())) {
                throw new AssertionError("Payload diagnostic escaped");
            }
        }
    }
}

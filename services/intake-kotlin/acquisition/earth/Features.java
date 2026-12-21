package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.Set;

/** Structural checks for geolocated snapshots. The selected GOL contract still owns semantics. */
final class Features {
    private static final Set<String> STAC = Set.of("1.0.0", "1.1.0");

    private Features() {}

    static void validate(String driver, JsonNode root) throws IOException {
        if ("FeatureCollection".equals(root.path("type").textValue())) {
            if (root.has("crs")) throw new Rejected();
            if (root.has("bbox")) Geometry.bounds(root.path("bbox"));
            if (root.has("links")) links(root.path("links"));
            JsonNode features = root.path("features");
            if (!features.isArray() || features.size() > 4096) throw new Rejected();
            if (features.isEmpty()) throw new Absent();
            for (var item : features) feature(driver, item);
        } else {
            feature(driver, root);
        }
    }

    private static void feature(String driver, JsonNode item) throws Rejected {
        JsonNode properties = item.path("properties");
        if (!"Feature".equals(item.path("type").textValue()) || !properties.isObject()
                || item.has("crs")) throw new Rejected();
        Geometry.validate(item.path("geometry"));
        if (item.has("bbox")) Geometry.bounds(item.path("bbox"));
        if (driver.equals("geojson")) return;
        text(item, "id");
        if (driver.equals("eumetsat")) {
            text(properties, "identifier");
            String[] period = text(properties, "date").split("/", 3);
            if (period.length > 2 || instant(period[0]).isAfter(instant(period[period.length - 1]))) {
                throw new Rejected();
            }
            return;
        }
        stac(item, properties, driver.equals("copernicus"));
    }

    private static void stac(JsonNode item, JsonNode properties, boolean copernicus) throws Rejected {
        JsonNode assets = item.path("assets");
        if (!STAC.contains(text(item, "stac_version")) || !item.has("bbox")
                || !assets.isObject()) throw new Rejected();
        links(item.path("links"));
        if (copernicus || item.has("collection")) text(item, "collection");
        if (properties.path("datetime").isNull()) {
            if (instant(text(properties, "start_datetime")).isAfter(instant(text(properties, "end_datetime")))) {
                throw new Rejected();
            }
        } else {
            instant(text(properties, "datetime"));
        }
        for (var asset : assets) reference(asset);
    }

    private static void links(JsonNode links) throws Rejected {
        if (!links.isArray()) throw new Rejected();
        for (var link : links) {
            text(link, "rel");
            reference(link);
        }
    }

    private static String text(JsonNode node, String key) throws Rejected {
        String value = node.path(key).textValue();
        if (value == null || value.isBlank() || value.length() > 2048
                || value.chars().anyMatch(Character::isISOControl)) throw new Rejected();
        return value;
    }

    private static Instant instant(String value) throws Rejected {
        try {
            if (value.length() < 20 || !value.endsWith("Z")) throw new Rejected();
            return OffsetDateTime.parse(value).toInstant();
        } catch (DateTimeParseException invalid) {
            throw new Rejected();
        }
    }

    private static void reference(JsonNode node) throws Rejected {
        try {
            URI uri = new URI(text(node, "href"));
            if (!("https".equals(uri.getScheme()) || "s3".equals(uri.getScheme()))
                    || uri.getHost() == null || uri.getUserInfo() != null || uri.getRawQuery() != null
                    || uri.getRawFragment() != null || !uri.equals(uri.normalize())) throw new Rejected();
        } catch (URISyntaxException invalid) {
            throw new Rejected();
        }
    }
}

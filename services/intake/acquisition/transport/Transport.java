package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.Set;
import java.util.regex.Pattern;
import org.w3c.dom.Element;
import org.w3c.dom.Node;

/** Read-only, bounded public transport, road, electricity and maritime snapshots. */
public final class Transport {
    private static final Set<String> DRIVERS = Set.of("gtfs", "gtfs-rt", "siri", "datex2", "rte", "ais");
    private static final String SIRI = "http://www.siri.org.uk/siri";
    private static final String DATEX = "http://datex2.eu/schema/2/2_0";
    private static final Pattern MMSI = Pattern.compile("[0-9]{9}");
    private static final Pattern DEGREES = Pattern.compile("-?[0-9]{1,3}(?:\\.[0-9]{1,10})?");

    private Transport() {}

    /**
     * Read the exact operator-approved path and preserve the original bytes for Gateway inspection.
     * @throws IOException on transport failure, lease mismatch or unsupported feed representation
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        require(DRIVERS.contains(job.driver()));
        byte[] content = Web.get(job, endpoint);
        validate(job.driver(), content);
        return Samples.of(job, content);
    }

    static void validate(String driver, byte[] content) throws IOException {
        try {
            switch (driver) {
                case "gtfs" -> Transit.schedule(content);
                case "gtfs-rt" -> Transit.realtime(content);
                case "siri" -> vehicleMonitoring(Document.xml(content));
                case "datex2" -> roadPublication(Document.xml(content));
                case "rte" -> consumption(Document.json(content));
                case "ais" -> positions(content);
                default -> throw new Rejected();
            }
        } catch (IOException | DateTimeParseException invalid) {
            throw new Rejected();
        }
    }

    private static void vehicleMonitoring(Element root) throws IOException {
        require(SIRI.equals(root.getNamespaceURI()) && "Siri".equals(root.getLocalName()));
        Element service = child(root, "ServiceDelivery");
        timestamp(child(service, "ResponseTimestamp"));
        Element delivery = child(service, "VehicleMonitoringDelivery");
        timestamp(child(delivery, "ResponseTimestamp"));
        require(service.getElementsByTagNameNS(SIRI, "ErrorCondition").getLength() == 0);
        var statuses = service.getElementsByTagNameNS(SIRI, "Status");
        for (int i = 0; i < statuses.getLength(); i++) {
            require("true".equals(statuses.item(i).getTextContent()));
        }
    }

    private static void roadPublication(Element root) throws IOException {
        require(DATEX.equals(root.getNamespaceURI()) && "d2LogicalModel".equals(root.getLocalName()));
        String version = root.getAttribute("modelBaseVersion");
        require(version.equals("2") || version.equals("2.0"));
        child(root, "exchange");
        timestamp(child(child(root, "payloadPublication"), "publicationTime"));
    }

    private static void timestamp(Element value) throws IOException {
        require(value.getChildNodes().getLength() == 1 && value.getFirstChild().getNodeType() == Node.TEXT_NODE);
        OffsetDateTime.parse(value.getTextContent());
    }

    private static Element child(Element parent, String name) throws IOException {
        Element found = null;
        for (Node node = parent.getFirstChild(); node != null; node = node.getNextSibling()) {
            if (node instanceof Element element && name.equals(element.getLocalName())) {
                require(found == null && parent.getNamespaceURI().equals(element.getNamespaceURI()));
                found = element;
            }
        }
        if (found == null) throw new Rejected();
        return found;
    }

    private static void consumption(JsonNode snapshot) throws IOException {
        JsonNode rows = snapshot.isObject() ? snapshot.path("results") : snapshot;
        require(rows.isArray() && !rows.isEmpty());
        for (JsonNode row : rows) {
            JsonNode mw = row.path("consommation");
            JsonNode time = row.path("date_heure");
            require(mw.isIntegralNumber() && mw.canConvertToLong() && mw.longValue() >= 0 && time.isTextual());
            OffsetDateTime.parse(time.textValue());
        }
    }

    /** Operator-projected, unquoted marine point CSV. Free-text passenger and vessel data is excluded. */
    private static void positions(byte[] bytes) throws IOException {
        var input = new ByteArrayInputStream(bytes);
        var decoder = StandardCharsets.US_ASCII.newDecoder();
        try (var reader = new BufferedReader(new InputStreamReader(input, decoder))) {
            require("MMSI,BaseDateTime,LAT,LON".equals(reader.readLine()));
            int count = 0;
            for (String line; (line = reader.readLine()) != null; ) {
                count++;
                require(count <= 50_000 && line.length() <= 96);
                String[] fields = line.split(",", 5);
                require(fields.length == 4 && MMSI.matcher(fields[0]).matches());
                LocalDateTime.parse(fields[1]);
                require(coordinate(fields[2], 90) && coordinate(fields[3], 180));
            }
            require(count != 0);
        }
    }

    private static boolean coordinate(String text, int limit) {
        return DEGREES.matcher(text).matches() && Math.abs(Double.parseDouble(text)) <= limit;
    }

    private static void require(boolean valid) throws Rejected {
        if (!valid) throw new Rejected();
    }
}

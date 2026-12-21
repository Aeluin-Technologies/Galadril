package galadril.acquisition;

import java.io.IOException;
import java.util.Set;

/** Reads one fixed metadata snapshot. No asset, pagination or schema link is ever followed. */
public final class Earth {
    private static final Set<String> DRIVERS = Set.of("copernicus", "stac", "firms", "eumetsat", "geojson");

    private Earth() {}

    /** Return the validated upstream bytes unchanged. Unknown profiles fail before network access. */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (!job.driver().equals(endpoint.driver()) || !DRIVERS.contains(job.driver())
                || !job.family().equals("earth") || job.token().isEmpty()) {
            throw new Rejected();
        }
        byte[] content = Web.get(job, endpoint);
        validate(job.driver(), content);
        return Samples.of(job, content);
    }

    static void validate(String driver, byte[] content) throws IOException {
        if (driver.equals("firms")) {
            FireDetections.validate(content);
            return;
        }
        if (!DRIVERS.contains(driver)) throw new Rejected();
        try {
            Features.validate(driver, Document.json(content));
        } catch (Absent empty) {
            throw empty;
        } catch (IOException malformed) {
            throw new Rejected();
        }
    }
}

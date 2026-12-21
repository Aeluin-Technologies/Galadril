package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.DateTimeException;
import java.time.LocalDate;
import java.util.HashSet;
import java.util.List;
import java.util.regex.Pattern;

/** Unquoted ASCII profile of NASA FIRMS active fire CSV exports. */
final class FireDetections {
    private static final Pattern NAME = Pattern.compile("[a-z][a-z0-9_]{0,31}");
    private static final Pattern TEXT = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,63}");
    private static final Pattern NUMBER = Pattern.compile("-?[0-9]{1,6}(?:[.][0-9]{1,12})?");
    private static final Pattern TIME = Pattern.compile("(?:[01][0-9]|2[0-3])[0-5][0-9]");
    private static final List<String> REQUIRED = List.of(
            "latitude", "longitude", "acq_date", "acq_time", "satellite", "instrument", "confidence", "frp");

    private FireDetections() {}

    static void validate(byte[] bytes) throws IOException {
        if (bytes.length > 2_097_152) throw new Rejected();
        var rows = new String(bytes, StandardCharsets.US_ASCII).lines().iterator();
        if (!rows.hasNext()) throw new Rejected();
        var headers = fields(rows.next());
        if (!headers.containsAll(REQUIRED) || new HashSet<>(headers).size() != headers.size()
                || !headers.stream().allMatch(header -> NAME.matcher(header).matches())) {
            throw new Rejected();
        }
        int count = 0;
        while (rows.hasNext()) {
            var values = fields(rows.next());
            if (++count > 50_000 || values.size() != headers.size()) throw new Rejected();
            for (int i = 0; i < values.size(); i++) {
                if (!valid(headers.get(i), values.get(i))) throw new Rejected();
            }
        }
        if (count == 0) throw new Absent();
    }

    private static List<String> fields(String line) throws Rejected {
        if (line.length() > 1024) throw new Rejected();
        var fields = List.of(line.split(",", 33));
        if (fields.size() > 32) throw new Rejected();
        return fields;
    }

    private static boolean valid(String name, String value) {
        try {
            return switch (name) {
                case "latitude" -> NUMBER.matcher(value).matches() && Math.abs(Double.parseDouble(value)) <= 90;
                case "longitude" -> NUMBER.matcher(value).matches() && Math.abs(Double.parseDouble(value)) <= 180;
                case "frp" -> NUMBER.matcher(value).matches() && Double.parseDouble(value) >= 0;
                case "acq_date" -> value.length() == 10 && LocalDate.parse(value).getYear() > 0;
                case "acq_time" -> TIME.matcher(value).matches();
                case "instrument" -> value.equals("MODIS") || value.equals("VIIRS");
                case "confidence" -> value.equals("l") || value.equals("n") || value.equals("h")
                        || (NUMBER.matcher(value).matches() && Double.parseDouble(value) >= 0
                            && Double.parseDouble(value) <= 100);
                default -> TEXT.matcher(value).matches() || NUMBER.matcher(value).matches();
            };
        } catch (DateTimeException malformed) {
            return false;
        }
    }
}

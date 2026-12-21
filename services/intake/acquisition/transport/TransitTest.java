package galadril.acquisition;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.zip.CRC32;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/** Independent schedule archives and raw protobuf vectors, without provider data. */
public final class TransitTest {
    private static final List<String> TABLES = List.of(
            "agency", "routes", "trips", "stops", "stop_times", "calendar_dates");

    private TransitTest() {}

    public static void main(String[] args) throws IOException {
        byte[] zip = schedule(TABLES, "");
        verifyDirectory(zip);
        verifyDirectory(schedule(TABLES, "", true));
        invalid(Arrays.copyOf(zip, zip.length - 1), false);
        invalid(schedule(TABLES.subList(1, TABLES.size()), ""), false);
        for (String extra : List.of("../bogus", "/abs", "sub/file", "Agency", "oversize")) {
            invalid(schedule(TABLES, extra), false);
        }

        // FeedMessage with header 2.0 and one vehicle identified by entity id A.
        byte[] snapshot = vehicle();
        Transit.realtime(snapshot);
        for (int length = 0; length < snapshot.length; length++) {
            if (length != 7) invalid(Arrays.copyOf(snapshot, length), true);
        }
        Transit.realtime(Arrays.copyOf(snapshot, 7));
        byte[] duplicate = Arrays.copyOf(snapshot, 2 * snapshot.length - 7);
        System.arraycopy(snapshot, 7, duplicate, snapshot.length, snapshot.length - 7);
        invalid(duplicate, true);
        invalid(new byte[] {10, 5, 10, 3, 48, 46, 48}, true);
        invalid(new byte[] {10, 5, 10, 3, 50, 46, 48, 18, 0}, true);
        invalid(new byte[] {10, 7, 10, 3, 50, 46, 48, 16, 1}, true);
        invalid(new byte[] {10, 5, 10, 3, 50, 46, 48, 10, 0}, true);
        invalid(new byte[] {10, -1, -1, -1, -1, 7}, true);
    }

    private static void verifyDirectory(byte[] zip) throws IOException {
        Transit.schedule(zip);
        int directory = ByteBuffer.wrap(zip).order(ByteOrder.LITTLE_ENDIAN).getInt(zip.length - 6);
        // Local header offset, compressed and uncompressed lengths, CRC, method, flags, disk.
        for (int field : List.of(42, 20, 24, 16, 10, 8, 34)) {
            for (int octet : List.of(0, 1)) {
                byte[] changed = zip.clone();
                changed[directory + field + octet] ^= 1;
                invalid(changed, false);
            }
        }
        byte[] overlap = zip.clone();
        int second = directory + 46 + "agency.txt".length();
        ByteBuffer.wrap(overlap).order(ByteOrder.LITTLE_ENDIAN).putInt(second + 42, 0);
        invalid(overlap, false);
    }

    static byte[] example() throws IOException { return schedule(TABLES, ""); }

    static byte[] vehicle() {
        // FeedMessage, entity A, VehiclePosition with a Position at 45 degrees north, 1 degree east.
        return new byte[] {10, 5, 10, 3, 50, 46, 48, 18, 17, 10, 1, 65, 34, 12,
                18, 10, 13, 0, 0, 52, 66, 21, 0, 0, -128, 63};
    }

    private static String table(String name) {
        return switch (name) {
            case "agency" -> "agency_name,agency_url,agency_timezone\nBus,https://example.org,UTC\n";
            case "stops" -> "stop_id,stop_name,stop_lat,stop_lon\nA,Oak,45,1\nB,Ash,45,1.1\n";
            case "routes" -> "route_id,route_short_name,route_type\nR,R1,3\n";
            case "trips" -> "route_id,service_id,trip_id\nR,S,T\n";
            case "stop_times" -> "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    + "T,08:00:00,08:00:00,A,1\nT,08:15:00,08:15:00,B,2\n";
            case "calendar_dates" -> "service_id,date,exception_type\nS,20270201,1\n";
            default -> throw new AssertionError("missing fixture table");
        };
    }

    private static byte[] schedule(List<String> tables, String extra) throws IOException {
        return schedule(tables, extra, false);
    }

    private static byte[] schedule(List<String> tables, String extra, boolean stored) throws IOException {
        var bytes = new ByteArrayOutputStream();
        try (var zip = new ZipOutputStream(bytes)) {
            for (String name : tables) {
                byte[] rows = table(name).getBytes(StandardCharsets.UTF_8);
                var entry = new ZipEntry(name + ".txt");
                if (stored) {
                    var crc = new CRC32();
                    crc.update(rows);
                    entry.setMethod(ZipEntry.STORED);
                    entry.setSize(rows.length);
                    entry.setCrc(crc.getValue());
                }
                zip.putNextEntry(entry);
                zip.write(rows);
            }
            if (!extra.isEmpty()) {
                zip.putNextEntry(new ZipEntry(extra + ".txt"));
                if (extra.equals("oversize")) {
                    byte[] chunk = new byte[8192];
                    Arrays.fill(chunk, (byte) 'a');
                    for (int i = 0; i < 4097; i++) zip.write(chunk);
                } else {
                    zip.write(65);
                }
            }
        }
        return bytes.toByteArray();
    }

    private static void invalid(byte[] input, boolean realtime) {
        try {
            if (realtime) Transit.realtime(input);
            else Transit.schedule(input);
            throw new AssertionError("invalid feed accepted");
        } catch (IOException expected) {
            // Rejection must be bounded and must not expose source content.
            if (expected.getCause() != null || expected.getMessage() != null) {
                throw new AssertionError("feed detail escaped");
            }
        }
    }
}

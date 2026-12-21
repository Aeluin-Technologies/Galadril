package galadril.acquisition;

import com.google.protobuf.CodedInputStream;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Container checks only. Keep the provider's original ZIP or protobuf bytes intact. */
final class Transit {
    private static final Pattern FILE = Pattern.compile("[a-z][a-z0-9_]{0,63}\\.txt");
    private static final Set<String> REQUIRED = Set.of(
            "agency.txt", "stops.txt", "routes.txt", "trips.txt", "stop_times.txt");

    private Transit() {}

    /** Fixed-stop schedules only. Never materialize entries in the filesystem. */
    static void schedule(byte[] bytes) throws IOException {
        try {
            checkArchive(bytes);
        } catch (IllegalArgumentException | IOException malformed) {
            throw new IOException();
        }
    }

    private static void checkArchive(byte[] bytes) throws IOException {
        // Restrict to single-disk ZIP32 without comments. Check directory boundaries before inflation.
        int end = bytes.length - 22;
        require(end >= 0);
        ByteBuffer trailer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
        require(trailer.getInt(end) == 0x06054b50 && trailer.getInt(end + 4) == 0
                && trailer.getShort(end + 20) == 0);
        int entries = trailer.getShort(end + 10);
        int directory = trailer.getInt(end + 16);
        require(entries > 0 && entries <= 64 && trailer.getShort(end + 8) == entries
                && directory > 0 && directory < end && trailer.getInt(end + 12) == end - directory);
        var locals = new HashMap<String, Local>();
        byte[] buffer = new byte[8192];
        int remaining = 32 * 1024 * 1024;
        int offset = 0;
        try (var zip = new ZipInputStream(new ByteArrayInputStream(bytes, 0, directory))) {
            for (ZipEntry file; (file = zip.getNextEntry()) != null; ) {
                String name = file.getName();
                require(locals.size() < entries && FILE.matcher(name).matches());
                for (int n; (n = zip.read(buffer)) != -1; ) {
                    remaining -= n;
                    require(remaining >= 0);
                }
                // ZipInputStream checks the CRC and resolves data descriptors at end of entry.
                require(file.getSize() > 0 && directory - offset >= ZipEntry.LOCHDR);
                int flags = unsigned(trailer, offset + ZipEntry.LOCFLG);
                var local = new Local(offset, flags, file);
                require(locals.putIfAbsent(name, local) == null);
                offset = local.next(trailer, directory);
            }
        }
        require(offset == directory && locals.size() == entries && locals.keySet().containsAll(REQUIRED)
                && (locals.containsKey("calendar.txt") || locals.containsKey("calendar_dates.txt")));
        verifyDirectory(trailer, directory, end, locals);
    }

    private static int unsigned(ByteBuffer data, int index) {
        return Short.toUnsignedInt(data.getShort(index));
    }

    /** Derive physical positions from the validated stream, independently of central offsets. */
    private record Local(int offset, int flags, ZipEntry file) {
        int next(ByteBuffer data, int directory) throws IOException {
            require(data.getInt(offset) == ZipEntry.LOCSIG && (flags & ~0x080e) == 0);
            long after = offset + (long) ZipEntry.LOCHDR + unsigned(data, offset + ZipEntry.LOCNAM)
                    + unsigned(data, offset + ZipEntry.LOCEXT) + file.getCompressedSize();
            require(file.getCompressedSize() > 0 && after <= directory);
            int position = Math.toIntExact(after);
            if ((flags & 8) == 0) {
                verifySizes(data, offset + ZipEntry.LOCCRC);
                return position;
            }
            require(data.getInt(offset + ZipEntry.LOCCRC) == 0
                    && data.getInt(offset + ZipEntry.LOCSIZ) == 0
                    && data.getInt(offset + ZipEntry.LOCLEN) == 0);
            require(directory - position >= ZipEntry.EXTHDR && data.getInt(position) == ZipEntry.EXTSIG);
            verifySizes(data, position + ZipEntry.EXTCRC);
            return position + ZipEntry.EXTHDR;
        }

        // ZIP32 stores these three fields consecutively in all three structures.
        void verifySizes(ByteBuffer data, int crcOffset) throws IOException {
            require(Integer.toUnsignedLong(data.getInt(crcOffset)) == file.getCrc()
                    && data.getInt(crcOffset + 4) == file.getCompressedSize()
                    && data.getInt(crcOffset + 8) == file.getSize());
        }
    }

    private static void verifyDirectory(ByteBuffer data, int offset, int end, Map<String, Local> locals)
            throws IOException {
        while (offset < end) {
            require(end - offset >= ZipEntry.CENHDR && data.getInt(offset) == ZipEntry.CENSIG);
            int length = unsigned(data, offset + ZipEntry.CENNAM);
            int next = offset + ZipEntry.CENHDR + length + unsigned(data, offset + ZipEntry.CENEXT)
                    + unsigned(data, offset + ZipEntry.CENCOM);
            require(next <= end && length <= 68 && unsigned(data, offset + ZipEntry.CENDSK) == 0);
            String name = new String(data.array(), offset + ZipEntry.CENHDR, length, StandardCharsets.US_ASCII);
            Local local = locals.remove(name);
            require(local != null && data.getInt(offset + ZipEntry.CENOFF) == local.offset()
                    && unsigned(data, offset + ZipEntry.CENFLG) == local.flags()
                    && unsigned(data, offset + ZipEntry.CENHOW) == local.file().getMethod());
            local.verifySizes(data, offset + ZipEntry.CENCRC);
            offset = next;
        }
        require(locals.isEmpty());
    }

    /** GTFS-RT 2.0 full snapshots. Nested trip, alert and vehicle payloads remain opaque. */
    static void realtime(byte[] bytes) throws IOException {
        var input = CodedInputStream.newInstance(bytes);
        var ids = new HashSet<String>();
        boolean header = false;
        try {
            while (!input.isAtEnd()) {
                int tag = input.readTag();
                int outer = input.pushLimit(input.readRawVarint32());
                if (tag == 10 && !header) {
                    checkHeader(input);
                    header = true;
                } else {
                    require(tag == 18 && ids.size() < 50_000);
                    require(ids.add(entityId(input)));
                }
                input.popLimit(outer);
            }
            require(header);
        } catch (IOException malformed) {
            throw new IOException();
        }
    }

    private static void checkHeader(CodedInputStream input) throws IOException {
        boolean version = false;
        boolean incrementality = false;
        while (!input.isAtEnd()) {
            switch (input.readTag()) {
                case 10 -> {
                    require(!version && "2.0".equals(input.readStringRequireUtf8()));
                    version = true;
                }
                case 16 -> {
                    require(!incrementality && input.readUInt64() == 0);
                    incrementality = true;
                }
                case 24 -> input.readUInt64();
                case 34 -> input.readStringRequireUtf8();
                default -> throw new IOException();
            }
        }
        require(version);
    }

    private static String entityId(CodedInputStream input) throws IOException {
        String id = null;
        boolean payload = false;
        while (!input.isAtEnd()) {
            int tag = input.readTag();
            switch (tag) {
                case 10 -> {
                    require(id == null);
                    id = input.readStringRequireUtf8();
                    require(!id.isBlank() && id.length() <= 512);
                }
                case 26, 34, 42 -> {
                    require(!payload && input.skipField(tag));
                    payload = true;
                }
                default -> throw new IOException();
            }
        }
        require(id != null && payload);
        return id;
    }

    private static void require(boolean valid) throws IOException {
        if (!valid) throw new IOException();
    }
}

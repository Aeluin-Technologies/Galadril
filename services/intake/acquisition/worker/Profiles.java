package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFileAttributes;
import java.nio.file.attribute.PosixFilePermission;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Validates the immutable deployment generation before opening any connector. */
final class Profiles {
    private static final Pattern NAME = Pattern.compile("[a-z][a-z0-9_-]{0,62}");
    private static final Set<PosixFilePermission> READ_ONLY = Set.of(
            PosixFilePermission.OWNER_READ, PosixFilePermission.GROUP_READ);
    private static final int MAX_BYTES = 8_388_608;
    private static final Set<String> NATIVE_READERS = Set.of(
            "http", "opcua", "camera", "geojson", "rte", "press", "plugin");

    private record Alias(String connection, String selection) {}
    enum Adapter {
        WEB("infrastructure", "http", "rest", "openapi", "websocket"),
        BROKER("infrastructure", "kafka", "mail"),
        STORAGE("infrastructure", "aws2-s3", "sql", "sftp"),
        MQTT("industrial", "paho-mqtt5"),
        INDUSTRIAL("industrial", "modbus", "coap", "tcp", "udp", "opcua", "plc4x"),
        EDGE("edge", "camera", "rtsp", "mediamtx", "ringil"),
        EARTH("earth", "copernicus", "stac", "firms", "eumetsat", "geojson"),
        TRANSPORT("transport", "gtfs", "gtfs-rt", "siri", "datex2", "rte", "ais"),
        FINANCE("finance", "open-banking", "powens", "fix", "rss", "atom", "press", "institutional"),
        PLUGIN("plugin", "plugin");

        private final String family;
        private final Set<String> drivers;

        Adapter(String family, String... drivers) {
            this.family = family;
            this.drivers = Set.of(drivers);
        }
    }

    private static final Map<String, Adapter> READERS = readers();

    private static Map<String, Adapter> readers() {
        var index = new HashMap<String, Adapter>();
        for (Adapter adapter : Adapter.values()) {
            for (String id : adapter.drivers) {
                if (index.put(id, adapter) != null) throw new IllegalStateException("duplicate driver");
            }
        }
        if (!index.keySet().containsAll(NATIVE_READERS)) throw new IllegalStateException("unknown driver");
        return Map.copyOf(index);
    }

    /** Fixed driver identifiers only. No deployment aliases or profile material. */
    static Map<String, String> installed(boolean nativeImage) {
        var result = new HashMap<String, String>();
        for (String id : nativeImage ? NATIVE_READERS : READERS.keySet()) {
            result.put(id, READERS.get(id).family);
        }
        return Map.copyOf(result);
    }

    record Route(Endpoint endpoint, int maxBytes, Adapter adapter) {
        @Override public String toString() { return "Route[redacted]"; }
    }

    private final String worker;
    private final String gateway;
    private final Map<Alias, Route> routes;

    private Profiles(String worker, String gateway, Map<Alias, Route> routes) {
        this.worker = worker;
        this.gateway = gateway;
        this.routes = Map.copyOf(routes);
    }

    String worker() { return worker; }
    String gateway() { return gateway; }

    /** Admit only the snapshot operations exercised in the packaged Native worker. */
    void requireNativeReaders() throws Rejected {
        for (Route route : routes.values()) {
            if (!NATIVE_READERS.contains(route.endpoint().driver())) throw new Rejected();
        }
    }

    /** Resolve both projected files together so rotating a Secret cannot mix generations. */
    static Path generation(Path root) throws IOException {
        Path mount = root.toRealPath();
        if (!mount.equals(root.toAbsolutePath().normalize())) throw new Rejected();
        Path profile = mount.resolve("profile.json").toRealPath();
        Path secret = mount.resolve("worker-key").toRealPath();
        if (!profile.startsWith(mount) || !profile.getParent().equals(secret.getParent())
                || !profile.endsWith("profile.json") || !secret.endsWith("worker-key")) {
            throw new Rejected();
        }
        return profile.getParent();
    }

    private static byte[] read(Path file, int minimum, int maximum) throws IOException {
        var attrs = Files.readAttributes(file, PosixFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        if (!attrs.isRegularFile() || !READ_ONLY.containsAll(attrs.permissions())
                || !attrs.permissions().contains(PosixFilePermission.OWNER_READ)
                || attrs.size() < minimum || attrs.size() > maximum) throw new Rejected();
        byte[] bytes = new byte[Math.toIntExact(attrs.size())];
        boolean complete = false;
        try {
            try (var input = Files.newByteChannel(file, StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS)) {
                var target = ByteBuffer.wrap(bytes);
                while (target.hasRemaining()) {
                    if (input.read(target) <= 0) throw new Rejected();
                }
                if (input.size() != bytes.length) throw new Rejected();
            }
            complete = true;
            return bytes;
        } finally {
            if (!complete) Arrays.fill(bytes, (byte) 0);
        }
    }

    static Profiles load(Path generation) throws IOException {
        byte[] bytes = read(generation.resolve("profile.json"), 1, 262_144);
        try {
            return parse(bytes);
        } finally {
            Arrays.fill(bytes, (byte) 0);
        }
    }

    /** The caller must immediately transfer the key and erase this array. */
    static byte[] key(Path generation) throws IOException {
        return read(generation.resolve("worker-key"), 32, 32);
    }

    private static String text(JsonNode node, String field) throws Rejected {
        String value = node.path(field).textValue();
        if (value == null) throw new Rejected();
        return value;
    }

    private static String name(JsonNode node, String field) throws Rejected {
        String value = text(node, field);
        if (!NAME.matcher(value).matches()) throw new Rejected();
        return value;
    }

    private static int number(JsonNode node, String field) throws Rejected {
        var value = node.path(field);
        if (!value.isInt()) throw new Rejected();
        return value.intValue();
    }

    static Profiles parse(byte[] json) throws IOException {
        var root = Document.json(json);
        var profiles = root.path("profiles");
        if (!root.isObject() || root.size() != 3 || !profiles.isArray()
                || profiles.isEmpty() || profiles.size() > 32) throw new Rejected();
        String gateway = text(root, "gateway");
        var control = Endpoint.gatewayOrigin(gateway);
        var routes = new HashMap<Alias, Route>();
        for (var entry : profiles) {
            var alias = new Alias(name(entry, "connection"), name(entry, "selection"));
            Route selected = route(entry);
            if (control.getHost().equals(selected.endpoint().host())
                    && control.getPort() == selected.endpoint().port()) throw new Rejected();
            if (routes.putIfAbsent(alias, selected) != null) throw new Rejected();
        }
        return new Profiles(name(root, "worker"), gateway, routes);
    }

    private static Route route(JsonNode entry) throws Rejected {
        int limit = number(entry, "maxBytes");
        if (entry.size() != 10 || limit < 1 || limit > MAX_BYTES) throw new Rejected();
        try {
            var endpoint = new Endpoint(name(entry, "driver"), text(entry, "host"),
                    number(entry, "port"), text(entry, "path"), number(entry, "timeoutMillis"),
                    text(entry, "username"), text(entry, "credential"));
            return new Route(endpoint, limit, adapter(endpoint.driver()));
        } catch (IllegalArgumentException invalid) {
            throw new Rejected();
        }
    }

    private static Adapter adapter(String driver) throws Rejected {
        Adapter adapter = READERS.get(driver);
        if (adapter == null) throw new Rejected();
        return adapter;
    }

    Route resolve(Job job) throws Rejected {
        Route route = routes.get(new Alias(job.connection(), job.selection()));
        if (job.token().isEmpty() || route == null || !route.endpoint().driver().equals(job.driver())
                || !route.adapter().family.equals(job.family()) || job.maxBytes() > route.maxBytes()) {
            throw new Rejected();
        }
        return route;
    }
}

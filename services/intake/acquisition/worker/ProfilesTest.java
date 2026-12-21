package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;

/** Synthetic operator mounts. No workload credential or external network access is required. */
public final class ProfilesTest {
    static final String PROFILE = """
            {"connection":"local","selection":"item","driver":"http","host":"127.0.0.1",
             "port":8765,"path":"/feed","timeoutMillis":2000,"username":"",
             "credential":"private-canary","maxBytes":1024}""";
    static final String LEASE = "a".repeat(64);

    static String config(String members) {
        return """
                {"worker":"worker","gateway":"http://127.0.0.1:8081","profiles":[%s]}""".formatted(members);
    }

    private static void verify(boolean valid) {
        if (!valid) throw new AssertionError("operator mount invariant");
    }

    @FunctionalInterface
    private interface Attempt {
        void run() throws IOException;
    }

    private static void rejected(Attempt attempt) throws IOException {
        try {
            attempt.run();
            throw new AssertionError("invalid mount accepted");
        } catch (IOException expected) {
            verify(expected.getCause() == null && !String.valueOf(expected.getMessage()).contains("canary"));
        }
    }

    private static Profiles parse(String config) throws IOException {
        return Profiles.parse(config.getBytes(StandardCharsets.UTF_8));
    }

    private static Job job(String connection, String selection, String driver, String family, String token, int max) {
        return new Job("source", 1, connection, selection, driver, token, false, max, family);
    }

    private static void assignments() throws IOException {
        var profiles = parse(config(PROFILE));
        verify(profiles.worker().equals("worker") && profiles.gateway().equals("http://127.0.0.1:8081"));
        verify(!profiles.toString().contains("canary"));
        var route = profiles.resolve(job("local", "item", "http", "infrastructure", LEASE, 1024));
        verify(route.endpoint().path().equals("/feed") && !route.toString().contains("canary"));
        for (Job denied : new Job[]{
                job("local", "item", "http", "infrastructure", LEASE, 1025),
                job("local", "item", "http", "infrastructure", "", 1024),
                job("other", "item", "http", "infrastructure", LEASE, 1),
                job("local", "other", "http", "infrastructure", LEASE, 1),
                job("local", "item", "plugin", "plugin", LEASE, 1),
                job("local", "item", "http", "industrial", LEASE, 1)}) {
            rejected(() -> profiles.resolve(denied));
        }
    }

    private static void documents() throws IOException {
        String valid = config(PROFILE);
        parse(valid).requireNativeReaders();
        rejected(() -> parse(valid.replace("8765", "8081")));
        String remote = valid.replace("http://127.0.0.1", "https://jobs.example.org")
                .replace("127.0.0.1", "jobs.example.org");
        parse(remote);
        rejected(() -> parse(remote.replace("8765", "8081")));
        for (String injection : new String[]{"{{endpoint}}", "${env:HOSTNAME}", "%2f", "?", "#",
                "\\u0000", "\\r\\n", "/..", ";option=true", "@", "\\u2215"}) {
            rejected(() -> parse(valid.replace("/feed", "/feed" + injection)));
            rejected(() -> parse(valid.replace("local", "local" + injection)));
        }
        for (String driver : new String[]{"sftp", "sql", "paho-mqtt5", "kafka", "modbus"}) {
            Profiles onlyJvm = parse(valid.replace("driver\":\"http", "driver\":\"" + driver));
            rejected(onlyJvm::requireNativeReaders);
        }
        for (String invalid : new String[]{
                config(""), config(PROFILE + "," + PROFILE), config(PROFILE + ",null"),
                valid.replace("1024", "1024.0"), valid.replace("1024", "\"1024\""),
                valid.replace("1024", "0"), valid.replace("1024", "8388609"),
                valid.replace("1024", "4294967297"), valid.replace("8765", "false"),
                valid.replace("8765", "8765,\"port\":1234"),
                valid.replace("2000", "2000,\"extra\":0"),
                valid.replace("profiles", "extra\":0,\"profiles"), valid + "{}",
                valid.replace("local", "../local"), valid.replace("item", "x:y"),
                valid.replace("driver\":\"http", "driver\":\"exec"),
                valid.replace("127.0.0.1", "169.254.169.254"),
                valid.replace("/feed", "/a/../file"), valid.replace("private-canary", "a b"),
                valid.replace("\"private-canary\"", "null"), valid.replace("worker\":\"worker", "worker\":\"1a")}) {
            rejected(() -> parse(invalid));
        }
        var entries = new java.util.ArrayList<String>();
        for (int i = 0; i < 32; i++) entries.add(PROFILE.replace("local", "alias" + i));
        parse(config(String.join(",", entries)));
        entries.add(PROFILE);
        rejected(() -> parse(config(String.join(",", entries))));
    }

    private static void mounts() throws IOException {
        Path root = Files.createTempDirectory(Path.of(System.getenv("TEST_TMPDIR")), "mount");
        Path generation = Files.createDirectory(root.resolve("..current"));
        Path profile = Files.writeString(generation.resolve("profile.json"), config(PROFILE));
        Path key = Files.write(generation.resolve("worker-key"), new byte[32]);
        Files.setPosixFilePermissions(profile, PosixFilePermissions.fromString("r--r-----"));
        Files.setPosixFilePermissions(key, PosixFilePermissions.fromString("r--------"));
        Files.createSymbolicLink(root.resolve("profile.json"), root.relativize(profile));
        Files.createSymbolicLink(root.resolve("worker-key"), root.relativize(key));
        verify(Profiles.load(Profiles.generation(root)).worker().equals("worker"));
        verify(Profiles.key(Profiles.generation(root)).length == 32);
        Path other = Files.createDirectory(root.resolve("..other"));
        Path replacement = Files.copy(key, other.resolve("worker-key"));
        Files.delete(root.resolve("worker-key"));
        Files.createSymbolicLink(root.resolve("worker-key"), root.relativize(replacement));
        rejected(() -> Profiles.generation(root));
        Files.delete(root.resolve("worker-key"));
        Files.createSymbolicLink(root.resolve("worker-key"), root.relativize(key));
        for (String mode : new String[]{"rw-------", "r--r--r--", "r-x------"}) {
            Files.setPosixFilePermissions(key, PosixFilePermissions.fromString(mode));
            rejected(() -> Profiles.key(Profiles.generation(root)));
        }
        for (int size : new int[]{0, 31, 33, 65536}) {
            Files.setPosixFilePermissions(key, PosixFilePermissions.fromString("rw-------"));
            Files.write(key, new byte[size]);
            Files.setPosixFilePermissions(key, PosixFilePermissions.fromString("r--------"));
            rejected(() -> Profiles.key(Profiles.generation(root)));
        }
        Files.setPosixFilePermissions(profile, PosixFilePermissions.fromString("rw-------"));
        Files.writeString(profile, " ".repeat(262145));
        Files.setPosixFilePermissions(profile, PosixFilePermissions.fromString("r--------"));
        rejected(() -> Profiles.load(Profiles.generation(root)));
        Path outside = Files.createTempDirectory(root.getParent(), "foreign");
        Path foreign = outside.resolve("profile.json");
        Files.writeString(foreign, config(PROFILE));
        Files.write(outside.resolve("worker-key"), new byte[32]);
        Files.setPosixFilePermissions(foreign, PosixFilePermissions.fromString("r--------"));
        Files.delete(root.resolve("profile.json"));
        Files.delete(root.resolve("worker-key"));
        Files.createSymbolicLink(root.resolve("profile.json"), foreign);
        Files.createSymbolicLink(root.resolve("worker-key"), outside.resolve("worker-key"));
        rejected(() -> Profiles.generation(root));
    }

    public static void main(String[] args) throws IOException {
        documents();
        assignments();
        mounts();
    }
}

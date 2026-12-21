package galadril.lint;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

/** Executes isolated, pinned CLIs against the exact Bazel inputs. */
public final class LintTest {
    private static final Path TEMP = Path.of(System.getenv("TEST_TMPDIR"));
    private static final Path JDK = Path.of(System.getProperty("java.home")).toAbsolutePath();
    private final String detekt;
    private final String ktlint;
    private final String plugin;
    private final String classpath;

    private LintTest(String[] args) throws IOException {
        detekt = absolute(args[0]);
        ktlint = absolute(args[1]);
        plugin = absolute(args[2]);
        classpath = String.join(":", Files.readAllLines(Path.of(args[3])).stream()
                .map(LintTest::absolute).toList());
        if (classpath.isBlank()) throw new AssertionError("Missing Kotlin classpath");
    }

    private static String absolute(String path) {
        return Path.of(path).toAbsolutePath().normalize().toString();
    }

    private static String run(Path root, String jar, String... options)
            throws IOException, InterruptedException {
        var command = new ArrayList<>(List.of(JDK.resolve("bin/java").toString(),
                "-Duser.home=" + TEMP, "-Djava.io.tmpdir=" + TEMP, "-XX:ActiveProcessorCount=2",
                "-Xmx1g", "-jar", jar));
        command.addAll(List.of(options));
        var process = new ProcessBuilder(command).directory(root.toFile())
                .redirectErrorStream(true).start();
        String output;
        try (var stream = process.getInputStream()) {
            output = new String(stream.readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
        }
        System.out.print(output);
        return (process.waitFor() == 0 ? "pass" : "fail") + "\n" + output;
    }

    private void inspect(Path root, int count, String... violations)
            throws IOException, InterruptedException {
        String result = run(root, detekt, "--input", root.toString(), "--classpath", classpath,
                "--analysis-mode", "full", "--fail-on-severity", "warning", "--jdk-home", JDK.toString(), "--jvm-target", "21", "--plugins", plugin);
        var receipts = result.lines().filter(line -> line.startsWith("GALADRIL_FILE "))
                .map(line -> line.substring("GALADRIL_FILE ".length())).sorted().toList();
        if (receipts.size() != count || !receipts.equals(sources(root))) {
            throw new AssertionError("Incomplete type-resolved analysis");
        }
        boolean clean = result.startsWith("pass\n") && !result.contains("GALADRIL_ERROR ");
        if (clean != (violations.length == 0)) throw new AssertionError("Unexpected policy outcome");
        for (String violation : violations) {
            if (!result.contains(violation)) throw new AssertionError("Missing " + violation);
        }
    }

    private void format(Path root, boolean valid) throws IOException, InterruptedException {
        String result = run(root, ktlint, sources(root).stream()
                .map(path -> root.relativize(Path.of(path)).toString()).toArray(String[]::new));
        if (valid != result.startsWith("pass\n") || (!valid && !result.contains("standard:"))) {
            throw new AssertionError("Unexpected ktlint outcome");
        }
    }

    private static List<String> sources(Path root) throws IOException {
        try (var files = Files.walk(root)) {
            return files.filter(path -> path.toString().endsWith(".kt"))
                    .map(Path::toString).sorted().toList();
        }
    }

    private static Path fixture(String name) throws IOException {
        Path root = Files.createDirectories(TEMP.resolve(name).resolve("controls"));
        Files.copy(Path.of("build/quality/kotlin/lint", name + ".kt.txt"), root.resolve(name + ".kt"));
        return root;
    }

    /** Runs paired controls or the production and test filegroups. */
    public static void main(String[] args) throws IOException, InterruptedException {
        var test = new LintTest(args);
        if (args[4].equals("controls")) {
            Path clean = fixture("Clean");
            test.inspect(clean, 1);
            test.format(clean, true);
            test.format(fixture("BadFormat"), false);
            test.inspect(fixture("Resolution"), 1, "UnnecessarySafeCall");
            test.inspect(fixture("Missing"), 1, "UNRESOLVED_REFERENCE");
            test.inspect(fixture("Documentation"), 1, "policy.kdoc");
            test.inspect(fixture("DynamicProducer"), 1, "policy.route");
            test.inspect(fixture("DynamicEndpoint"), 1, "policy.route");
            test.inspect(fixture("Violations"), 1, "policy.null", "policy.cast", "policy.loss",
                    "policy.result", "policy.suppress", "policy.task", "policy.exception",
                    "policy.danger", "policy.ffi", "policy.kdoc", "policy.any",
                    "policy.unsigned", "policy.nestedAny", "policy.platform", "policy.route");
            return;
        }

        Path root = Files.createDirectory(TEMP.resolve("sources"));
        for (int i = 5; i < args.length; i++) {
            Path destination = root.resolve(args[i]);
            Files.createDirectories(destination.getParent());
            Files.copy(Path.of(args[i]), destination);
        }
        if (args.length <= 5) throw new AssertionError("No sources");
        test.inspect(root, args.length - 5);
        test.format(root, true);
    }
}

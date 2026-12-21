package galadril.build;

import io.quarkus.bootstrap.runner.SerializedApplication;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

/** Enforces the locked trace SDK and queue identities before signing off the JVM layout. */
public final class VerifyLayout {
    private static void requireIdentical(Path expected, Path actual) throws IOException {
        if (Files.mismatch(expected, actual) != -1) {
            throw new IOException("Unexpected fast-jar artifact " + actual.getFileName());
        }
    }

    /** Verify inputs before creating a new output tree. Never edit Quarkus action outputs. */
    public static void main(String[] args) throws IOException {
        Path input = Path.of(args[0]).resolve("quarkus-app");
        Path queues = Path.of(args[1]);
        Path trace = Path.of(args[2]);
        Path root = Path.of(args[3]).resolve("quarkus-app").toAbsolutePath();
        Path lib = input.resolve("lib/main");
        Path sdk = lib.resolve("io.opentelemetry.opentelemetry-sdk-trace-1.57.0.jar");
        Path target = lib.resolve("org.jctools.jctools-core-4.0.5.jar");
        requireIdentical(trace, sdk);
        // rules_quarkus 1.0.2 can attribute the trace SDK to its embedded
        // JCTools POM. Repair only that exact duplicate, never an unknown jar.
        boolean duplicate = Files.mismatch(queues, target) != -1;
        if (duplicate) requireIdentical(trace, target);

        try (var paths = Files.walk(input)) {
            for (Path entry : paths.sorted().toList()) {
                Path output = root.resolve(input.relativize(entry));
                if (Files.isDirectory(entry)) {
                    Files.createDirectories(output);
                } else if (!duplicate || !entry.equals(input.resolve("quarkus/quarkus-application.dat"))) {
                    Files.copy(entry.equals(target) ? queues : entry, output);
                }
            }
        }
        requireIdentical(queues, root.resolve(input.relativize(target)));
        if (duplicate) index(root);
    }

    /** Quarkus indexes the packages in each jar. Preserve its boot precedence and classpath order. */
    private static void index(Path root) throws IOException {
        var classpath = new ArrayList<Path>();
        var boot = new ArrayList<Path>();
        for (String folder : List.of("quarkus", "app", "lib/boot", "lib/main")) {
            try (var entries = Files.list(root.resolve(folder))) {
                var jars = entries.filter(file -> file.toString().endsWith(".jar")).sorted().toList();
                classpath.addAll(jars);
                if (folder.equals("lib/boot")) boot.addAll(jars);
            }
        }

        Path data = root.resolve("quarkus/quarkus-application.dat");
        try (var output = Files.newOutputStream(data)) {
            SerializedApplication.write(output, "io.quarkus.runner.GeneratedMain", root, classpath, boot);
        }
    }
}

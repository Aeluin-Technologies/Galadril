package galadril.quality;

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.jar.JarFile;
import org.jacoco.core.tools.ExecFileLoader;

/** Runs one fresh, isolated measurement under the Bazel test JVM's pinned JDK. */
public final class Campaign {
  public static void main(String[] args) throws Exception {
    var output = Path.of(System.getenv("TEST_UNDECLARED_OUTPUTS_DIR")).toAbsolutePath();
    var temporary = Path.of(System.getenv("TEST_TMPDIR")).toAbsolutePath();
    var inventory = new Inventory();
    var jars = new ArrayList<Path>();
    for (String input : Arrays.copyOfRange(args, 2, args.length)) {
      if (input.endsWith(".jar")) {
        jars.add(Path.of(input));
      } else {
        inventory.addSource(Path.of(input));
      }
    }

    var main = Files.createDirectory(temporary.resolve("production"));
    var tests = Files.createDirectory(temporary.resolve("tests"));
    var originals = new HashSet<Path>();
    for (var jar : jars) {
      originals.add(jar.toRealPath());
      Inventory.receipt(jar.toString(), Files.readAllBytes(jar));
      boolean production = !jar.equals(jars.get(0));
      unpack(jar, production ? main : tests, production ? inventory : null);
    }
    var methods = inventory.methods();
    String classpath = classpath(main, tests, originals);
    if (args[0].equals("coverage")) {
      var exec = output.resolve("jacoco.exec");
      run("-javaagent:" + args[1] + "=append=false,destfile=" + exec + ",includes=galadril.intake.*",
          "-cp", classpath, "org.junit.platform.console.ConsoleLauncher",
          "execute", "--fail-if-no-tests", "--scan-class-path=" + tests, "--include-classname=.*");
      var loader = new ExecFileLoader();
      loader.load(exec.toFile());
      inventory.checkCoverage(loader.getExecutionDataStore());
    } else if (args[0].equals("mutation")) {
      run("-cp", classpath, "org.pitest.mutationtest.commandline.MutationCoverageReport",
          "--reportDir", output.toString(), "--sourceDirs", "services/intake-kotlin/src/main/kotlin",
          "--targetClasses", "galadril.intake.*", "--mutableCodePaths", main.toString(),
          "--targetTests", "galadril.*", "--threads", "1", "--outputFormats", "XML",
          "--jvmPath", javaBinary(), "--failWhenNoMutations", "true");
      try (var files = Files.walk(output)) {
        var reports = files.filter(path -> path.endsWith("mutations.xml")).toList();
        if (reports.size() != 1) {
          throw new IllegalStateException("missing or ambiguous PIT report");
        }
        Evidence.requireBaseline(Evidence.checkMutations(reports.get(0), methods));
      }
    } else {
      throw new IllegalArgumentException("unknown campaign");
    }
  }

  private static void unpack(Path path, Path directory, Inventory inventory) throws Exception {
    try (var jar = new JarFile(path.toFile())) {
      var entries = jar.entries();
      while (entries.hasMoreElements()) {
        var entry = entries.nextElement();
        if (!entry.getName().endsWith(".class")) {
          continue;
        }
        var target = directory.resolve(entry.getName()).normalize();
        if (!target.startsWith(directory) || Files.exists(target)) {
          throw new IllegalStateException("invalid class path " + target);
        }
        Files.createDirectories(target.getParent());
        // PIT and the live JaCoCo agent each need the compiler output before
        // Bazel's offline probes. Keep the offline classes for the parent test.
        var original = jar.getJarEntry(entry.getName() + ".uninstrumented");
        try (var stream = jar.getInputStream(original == null ? entry : original)) {
          Files.copy(stream, target);
        }
        if (inventory != null) {
          inventory.addClass(Files.readAllBytes(target));
        }
      }
    }
  }

  private static String classpath(Path main, Path tests, Set<Path> originals) throws Exception {
    // PIT scans directories by default. Replace the jars to avoid duplicate class definitions.
    var paths = new ArrayList<>(List.of(main.toString(), tests.toString()));
    for (String entry : System.getProperty("java.class.path").split(File.pathSeparator)) {
      var path = Path.of(entry).toAbsolutePath();
      if (!originals.contains(path.toRealPath())) {
        paths.add(path.toString());
      }
    }
    return String.join(File.pathSeparator, paths);
  }

  private static String javaBinary() {
    return Path.of(System.getProperty("java.home"), "bin", "java").toString();
  }

  private static void run(String... args) throws Exception {
    var command = new ArrayList<>(List.of(javaBinary(), "-Xmx768m",
        "-Djava.util.logging.manager=org.jboss.logmanager.LogManager"));
    command.addAll(List.of(args));
    int status = new ProcessBuilder(command).inheritIO().start().waitFor();
    if (status != 0) {
      throw new IllegalStateException("measurement JVM failed with exit code " + status);
    }
  }
}

package galadril.build;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.jar.JarEntry;
import java.util.jar.JarFile;
import java.util.jar.JarOutputStream;

/** Copies the original bytecode stored alongside Bazel's offline coverage probes. */
public final class OriginalJar {
  private static final String ORIGINAL = ".uninstrumented";

  /** Requires an exact pair for every class. A truncated coverage archive cannot be packaged. */
  public static void main(String[] args) throws IOException {
    try (var jar = new JarFile(args[0]);
        var out = new JarOutputStream(Files.newOutputStream(Path.of(args[1])))) {
      var entries = jar.entries();
      int classes = 0;
      int originals = 0;
      while (entries.hasMoreElements()) {
        var entry = entries.nextElement();
        var name = entry.getName();
        if (name.endsWith(".class" + ORIGINAL)) {
          originals++;
          continue;
        }
        if (name.endsWith("-paths-for-coverage.txt")) {
          continue;
        }
        if (name.endsWith(".class")) {
          entry = jar.getJarEntry(name + ORIGINAL);
          if (entry == null) {
            throw new IllegalStateException("Missing original class " + name);
          }
          classes++;
        }
        var copy = new JarEntry(name);
        copy.setTimeLocal(java.time.LocalDateTime.of(1980, 1, 1, 0, 0));
        out.putNextEntry(copy);
        try (var stream = jar.getInputStream(entry)) {
          stream.transferTo(out);
        }
        out.closeEntry();
      }
      if (classes == 0 || originals != classes) {
        throw new IllegalStateException("Unpaired coverage classes in " + args[0]);
      }
    }
  }
}

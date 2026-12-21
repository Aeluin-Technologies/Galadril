package galadril.quality;

import galadril.quality.Evidence.Method;
import galadril.quality.Evidence.Source;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import org.jacoco.core.analysis.Analyzer;
import org.jacoco.core.analysis.CoverageBuilder;
import org.jacoco.core.data.ExecutionDataStore;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.Label;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.MethodNode;

/** Joins compiled methods to Bazel source inputs using package, SourceFile and line tables. */
final class Inventory {
  private record Input(String filename, long lines) {}

  private final Map<String, Input> sources = new HashMap<>();
  private final Set<String> mapped = new HashSet<>();
  private final Map<Method, Source> executable = new HashMap<>();
  private final Set<Method> generated = new HashSet<>();
  private final Map<String, byte[]> classes = new TreeMap<>();

  void addSource(Path path) throws IOException, NoSuchAlgorithmException {
    String[] parts = path.toString().split("/src/main/kotlin/", 2);
    if (parts.length != 2 || !parts[1].endsWith(".kt")) {
      throw new IllegalStateException("unknown Kotlin source root " + path);
    }
    String key = parts[1];
    byte[] bytes = Files.readAllBytes(path);
    long lines = new String(bytes, StandardCharsets.UTF_8).lines().count();
    var source = new Input(path.getFileName().toString(), lines);
    if (sources.putIfAbsent(key, source) != null) {
      throw new IllegalStateException("duplicate source " + key);
    }
    receipt(path.toString(), bytes);
  }

  static void receipt(String name, byte[] bytes) throws NoSuchAlgorithmException {
    var digest = MessageDigest.getInstance("SHA-256").digest(bytes);
    System.out.println(HexFormat.of().formatHex(digest) + "  " + name);
  }

  void addClass(byte[] bytes) {
    var reader = new ClassReader(bytes);
    String owner = reader.getClassName();
    if (classes.putIfAbsent(owner, bytes) != null) {
      throw new IllegalStateException("duplicate class " + owner);
    }
    reader.accept(new ClassVisitor(Opcodes.ASM9) {
      private final boolean enumeration = (reader.getAccess() & Opcodes.ACC_ENUM) != 0
          && "java/lang/Enum".equals(reader.getSuperName());
      private final ArrayList<String> constants = new ArrayList<>();
      private Input source;
      private boolean singleton;

      @Override
      public org.objectweb.asm.FieldVisitor visitField(int flags, String name, String descriptor,
          String signature, Object value) {
        int constant = Opcodes.ACC_STATIC | Opcodes.ACC_FINAL;
        if (enumeration && (flags & (constant | Opcodes.ACC_ENUM)) == (constant | Opcodes.ACC_ENUM)
            && descriptor.equals("L" + owner + ";")) {
          constants.add(name);
        }
        if ((flags & constant) == constant && ((name.equals("INSTANCE")
            && descriptor.equals("L" + owner + ";")) || (name.equals("Companion")
            && descriptor.equals("L" + owner + "$Companion;")))) {
          singleton = true;
        }
        return null;
      }

      @Override
      public void visitSource(String filename, String debug) {
        String key = owner.substring(0, owner.lastIndexOf('/') + 1) + filename;
        source = sources.get(key);
        if (source == null) {
          throw new IllegalStateException("source identity mismatch " + key);
        }
        mapped.add(key);
      }

      @Override
      public MethodVisitor visitMethod(int flags, String name, String descriptor,
          String signature, String[] exceptions) {
        var method = new Method(owner.replace('/', '.'), name, descriptor);
        if ((flags & Opcodes.ACC_ABSTRACT) != 0) {
          System.out.println("abstract " + method);
          return null;
        }
        return new MethodNode(Opcodes.ASM9, flags, name, descriptor, signature, exceptions) {
          private final Set<Integer> lines = new HashSet<>();

          @Override
          public void visitLineNumber(int line, Label start) {
            if (source == null || line <= 0 || line > source.lines()) {
              throw new IllegalStateException("unmapped bytecode " + method + ":" + line);
            }
            lines.add(line);
          }

          @Override
          public void visitEnd() {
            boolean synthetic = (flags & Opcodes.ACC_SYNTHETIC) != 0;
            // Kotlin assigns the object declaration's line to the empty private
            // singleton constructor. JaCoCo filters this exact forwarding sequence.
            boolean initializer = (lines.isEmpty() || (descriptor.equals("()V") && name.equals("<init>")))
                && Initializers.trivial(owner, singleton, this);
            boolean accessor = synthetic && name.startsWith("access$");
            boolean enumMethod = enumeration && source != null
                && EnumMethods.generated(owner, constants, this, lines.isEmpty());
            if (initializer || enumMethod || (!name.startsWith("<") && (Evidence.bridge(flags) || accessor))) {
              generated.add(method);
              System.out.println("compiler plumbing " + method);
            } else if (!lines.isEmpty()) {
              executable.put(method, new Source(source.filename(), lines));
              System.out.println((synthetic ? "synthetic with source " : "mapped ") + method);
            } else {
              throw new IllegalStateException("missing measurement " + method);
            }
          }
        };
      }
    }, ClassReader.SKIP_FRAMES);
  }

  Map<Method, Source> methods() {
    if (executable.isEmpty() || !mapped.equals(sources.keySet())) {
      throw new IllegalStateException("unmatched Kotlin sources " + sources.keySet() + " vs " + mapped);
    }
    return Map.copyOf(executable);
  }

  void checkCoverage(ExecutionDataStore data) throws IOException {
    var remaining = new HashSet<>(methods().keySet());
    var builder = new CoverageBuilder();
    var analyzer = new Analyzer(data, builder);
    for (var entry : classes.entrySet()) {
      analyzer.analyzeClass(entry.getValue(), entry.getKey());
    }
    if (!builder.getNoMatchClasses().isEmpty()) {
      throw new IllegalStateException("JaCoCo class identity mismatch " + builder.getNoMatchClasses());
    }
    int missed = 0;
    for (var type : builder.getClasses()) {
      for (var item : type.getMethods()) {
        var method = new Method(type.getName().replace('/', '.'), item.getName(), item.getDesc());
        if (generated.contains(method)) {
          System.out.println("generated instructions " + method + " " + item.getInstructionCounter());
          continue;
        }
        if (!remaining.remove(method)) {
          throw new IllegalStateException("unknown method " + method);
        }
        var lines = item.getLineCounter();
        var branches = item.getBranchCounter();
        var points = branches.getTotalCount() > 0 ? branches : lines;
        int complexity = item.getComplexityCounter().getTotalCount();
        double score = Evidence.score(complexity, points.getCoveredCount(), points.getTotalCount());
        System.out.printf("%s:%d %s lines=%s branches=%s CC=%d CRAP=%.4f %s%n",
            type.getSourceFileName(), item.getFirstLine(), method, lines, branches,
            complexity, score, score >= 10 ? "review" : "");
        Evidence.checkScore(score);
        missed += lines.getMissedCount();
      }
    }
    if (!remaining.isEmpty() || missed > 0) {
      throw new IllegalStateException("missing measurement " + remaining + ", missed lines " + missed);
    }
  }
}

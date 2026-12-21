package galadril.quality;

import galadril.build.OriginalJar;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.Set;
import java.util.jar.JarEntry;
import java.util.jar.JarFile;
import java.util.jar.JarOutputStream;
import org.jacoco.core.data.ExecutionDataStore;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Label;
import org.objectweb.asm.Opcodes;

/** Positive and negative controls for the Kotlin evidence gates. */
public final class Controls {
  public static void main(String[] args) throws Exception {
    checkArchive();
    checkBytecode();
    if (Evidence.score(4, 1, 2) != 6 || Evidence.score(4, 0, 2) != 20) {
      throw new AssertionError("CRAP must preserve fractional and zero coverage");
    }
    rejects("missing measurement", () -> Evidence.score(1, 0, 0));
    rejects("high CRAP", () -> Evidence.checkScore(30.01));
    Evidence.checkScore(30);

    var source = new Evidence.Source("Demo.kt", Set.of(2));
    var method = new Evidence.Method("demo.Demo", "check", "()Z");
    var methods = Map.of(method, source);
    var file = Path.of(System.getenv("TEST_TMPDIR"), "mutations.xml");
    String killed = """
        <mutations><mutation detected="true" status="KILLED">
        <sourceFile>Demo.kt</sourceFile><mutatedClass>demo.Demo</mutatedClass>
        <mutatedMethod>check</mutatedMethod><methodDescription>()Z</methodDescription>
        <lineNumber>2</lineNumber><mutator>BooleanTrueReturnValsMutator</mutator>
        <killingTest>demo.Test</killingTest></mutation></mutations>
        """;
    var killedMutants = Evidence.checkMutations(Files.writeString(file, killed), methods);
    rejects("missing baseline", () -> Evidence.requireBaseline(killedMutants));
    String mutators = "org.pitest.mutationtest.engine.gregor.mutators.";
    var previewOnly = Set.of(
        new Evidence.Mutation(new Evidence.Method("galadril.intake.domain.RowCount", "batches", "()I"),
            mutators + "MathMutator"),
        new Evidence.Mutation(new Evidence.Method("galadril.intake.application.PreviewBatches", "plan",
            "(Ljava/lang/Integer;)Lgaladril/intake/application/Preview;"),
            mutators + "NegateConditionalsMutator"));
    rejects("missing baseline", () -> Evidence.requireBaseline(previewOnly));
    rejects("empty campaign", () -> Evidence.checkMutations(
        Files.writeString(file, "<mutations/>"), methods));
    rejects("source identity", () -> Evidence.checkMutations(
        Files.writeString(file, killed.replace("Demo.kt", "Other.kt")), methods));
    rejects("source identity", () -> Evidence.checkMutations(
        Files.writeString(file, killed.replace("()Z", "()V")), methods));
    rejects("source identity", () -> Evidence.checkMutations(
        Files.writeString(file, killed.replace(">2<", ">4<")), methods));
    for (String status : new String[] {"SURVIVED", "NO_COVERAGE", "TIMED_OUT", "RUN_ERROR"}) {
      rejects(status, () -> Evidence.checkMutations(
          Files.writeString(file, killed.replace("KILLED", status)), methods));
    }
    if (!Evidence.bridge(Opcodes.ACC_SYNTHETIC | Opcodes.ACC_BRIDGE)
        || Evidence.bridge(Opcodes.ACC_SYNTHETIC) || Evidence.bridge(0)) {
      throw new AssertionError("synthetic lambdas and ordinary methods are not bridges");
    }
  }

  private static void checkArchive() throws Exception {
    var directory = Path.of(System.getenv("TEST_TMPDIR"));
    var input = directory.resolve("offline.jar");
    var output = directory.resolve("original.jar");
    String[] paths = {input.toString(), output.toString()};
    try (var jar = new JarOutputStream(Files.newOutputStream(input))) {
      jar.putNextEntry(new JarEntry("Demo.class"));
      jar.write(1);
    }
    rejects("Missing original class", () -> OriginalJar.main(paths));
    try (var jar = new JarOutputStream(Files.newOutputStream(input))) {
      jar.putNextEntry(new JarEntry("Demo.class.uninstrumented"));
      jar.write(2);
    }
    rejects("Unpaired coverage classes", () -> OriginalJar.main(paths));
    try (var jar = new JarOutputStream(Files.newOutputStream(input))) {
      jar.putNextEntry(new JarEntry("Demo.class"));
      jar.write(1);
      jar.putNextEntry(new JarEntry("Demo.class.uninstrumented"));
      jar.write(2);
      jar.putNextEntry(new JarEntry("META-INF/services/listener"));
      jar.write(3);
    }
    OriginalJar.main(paths);
    try (var jar = new JarFile(output.toFile());
        var type = jar.getInputStream(jar.getJarEntry("Demo.class"));
        var resource = jar.getInputStream(jar.getJarEntry("META-INF/services/listener"))) {
      if (jar.size() != 2 || type.read() != 2 || resource.read() != 3) {
        throw new AssertionError("Original bytecode and plugin resources must remain paired");
      }
    }
  }

  private static void checkBytecode() throws Exception {
    var file = Path.of(System.getenv("TEST_TMPDIR"), "src/main/kotlin/demo/Demo.kt");
    Files.createDirectories(file.getParent());
    Files.writeString(file, "package demo\nclass Demo { fun check() = true }\n");
    var inventory = new Inventory();
    inventory.addSource(file);
    rejects("unmatched Kotlin sources", inventory::methods);
    inventory.addClass(example("Demo", "Demo.kt", 2));
    if (inventory.methods().size() != 1) {
      throw new AssertionError("method inventory");
    }
    rejects("missed lines 1", () -> inventory.checkCoverage(new ExecutionDataStore()));
    var stale = new ExecutionDataStore();
    stale.get(17L, "demo/Demo", 1);
    rejects("class identity mismatch", () -> inventory.checkCoverage(stale));
    inventory.addClass(constructor("Forwarder", false, false));
    inventory.addClass(constructor("Default", true, true));
    if (inventory.methods().size() != 2 || inventory.methods().keySet().stream()
        .noneMatch(method -> method.owner().equals("demo.Default") && method.name().equals("<init>"))) {
      throw new AssertionError("branching default arguments must remain measurable");
    }
    rejects("missing measurement", () -> inventory.addClass(constructor("Unknown", true, false)));
    rejects("source identity", () -> inventory.addClass(example("Other", "Foreign.kt", 2)));
    rejects("unmapped bytecode", () -> inventory.addClass(example("Extra", "Demo.kt", 3)));
    rejects("missing measurement", () -> inventory.addClass(example("NoLines", "Demo.kt", 0)));
    inventory.addClass(enumValues("Decision", true, false));
    rejects("missing measurement", () -> inventory.addClass(enumValues("Impostor", false, false)));
    rejects("missing measurement", () -> inventory.addClass(enumValues("Effect", true, true)));
    checkEnumInitialization(file);
  }

  private static void checkEnumInitialization(Path file) throws Exception {
    var inventory = new Inventory();
    inventory.addSource(file);
    inventory.addClass(enumConstructor("Action", true));
    inventory.addClass(enumConstructor("Status", false));
    var action = new Evidence.Method("demo.Action", "<init>", "(Ljava/lang/String;I)V");
    if (!inventory.methods().keySet().equals(Set.of(action))) {
      throw new AssertionError("Only the plain enum super call may be classified as generated");
    }
  }

  private static byte[] enumConstructor(String name, boolean effect) {
    var writer = new ClassWriter(ClassWriter.COMPUTE_FRAMES);
    String owner = "demo/" + name;
    writer.visit(Opcodes.V17, Opcodes.ACC_PUBLIC | Opcodes.ACC_ENUM, owner, null, "java/lang/Enum", null);
    writer.visitSource("Demo.kt", null);
    String descriptor = "(Ljava/lang/String;I)V";
    var method = writer.visitMethod(Opcodes.ACC_PRIVATE, "<init>", descriptor, null, null);
    method.visitCode();
    var label = new Label();
    method.visitLabel(label);
    method.visitLineNumber(2, label);
    method.visitVarInsn(Opcodes.ALOAD, 0);
    method.visitVarInsn(Opcodes.ALOAD, 1);
    method.visitVarInsn(Opcodes.ILOAD, 2);
    method.visitMethodInsn(Opcodes.INVOKESPECIAL, "java/lang/Enum", "<init>", descriptor, false);
    if (effect) {
      method.visitMethodInsn(Opcodes.INVOKESTATIC, owner, "publish", "()V", false);
    }
    method.visitInsn(Opcodes.RETURN);
    method.visitMaxs(0, 0);
    method.visitEnd();
    writer.visitEnd();
    return writer.toByteArray();
  }

  private static byte[] enumValues(String name, boolean enumeration, boolean effect) {
    var writer = new ClassWriter(ClassWriter.COMPUTE_FRAMES);
    String owner = "demo/" + name;
    String array = "[L" + owner + ";";
    writer.visit(Opcodes.V17, Opcodes.ACC_PUBLIC | (enumeration ? Opcodes.ACC_ENUM : 0), owner,
        null, enumeration ? "java/lang/Enum" : "java/lang/Object", null);
    writer.visitSource("Demo.kt", null);
    var method = writer.visitMethod(Opcodes.ACC_PUBLIC | Opcodes.ACC_STATIC, "values", "()" + array,
        null, null);
    method.visitCode();
    if (effect) {
      method.visitMethodInsn(Opcodes.INVOKESTATIC, owner, "publish", "()V", false);
    }
    method.visitFieldInsn(Opcodes.GETSTATIC, owner, "$VALUES", array);
    method.visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Object", "clone", "()Ljava/lang/Object;", false);
    method.visitTypeInsn(Opcodes.CHECKCAST, array);
    method.visitInsn(Opcodes.ARETURN);
    method.visitMaxs(0, 0);
    method.visitEnd();
    writer.visitEnd();
    return writer.toByteArray();
  }

  private static byte[] constructor(String name, boolean branching, boolean mapped) {
    var writer = new ClassWriter(ClassWriter.COMPUTE_FRAMES);
    String owner = "demo/" + name;
    writer.visit(Opcodes.V17, Opcodes.ACC_PUBLIC, owner, null, "java/lang/Object", null);
    writer.visitSource("Demo.kt", null);
    var method = writer.visitMethod(Opcodes.ACC_PUBLIC | Opcodes.ACC_SYNTHETIC, "<init>",
        "(ILkotlin/jvm/internal/DefaultConstructorMarker;)V", null, null);
    method.visitCode();
    var start = new Label();
    method.visitLabel(start);
    if (mapped) {
      method.visitLineNumber(2, start);
    }
    if (branching) {
      var skip = new Label();
      method.visitVarInsn(Opcodes.ILOAD, 1);
      method.visitJumpInsn(Opcodes.IFEQ, skip);
      method.visitInsn(Opcodes.ICONST_1);
      method.visitVarInsn(Opcodes.ISTORE, 1);
      method.visitLabel(skip);
    }
    method.visitVarInsn(Opcodes.ALOAD, 0);
    method.visitVarInsn(Opcodes.ILOAD, 1);
    method.visitMethodInsn(Opcodes.INVOKESPECIAL, owner, "<init>", "(I)V", false);
    method.visitInsn(Opcodes.RETURN);
    method.visitMaxs(0, 0);
    method.visitEnd();
    writer.visitEnd();
    return writer.toByteArray();
  }

  private static byte[] example(String owner, String source, int line) {
    var writer = new ClassWriter(0);
    writer.visit(Opcodes.V17, Opcodes.ACC_PUBLIC, "demo/" + owner, null, "java/lang/Object", null);
    writer.visitSource(source, null);
    var method = writer.visitMethod(Opcodes.ACC_PUBLIC, "check", "()Z", null, null);
    method.visitCode();
    var label = new Label();
    method.visitLabel(label);
    if (line > 0) {
      method.visitLineNumber(line, label);
    }
    method.visitInsn(Opcodes.ICONST_1);
    method.visitInsn(Opcodes.IRETURN);
    method.visitMaxs(1, 1);
    method.visitEnd();
    writer.visitEnd();
    return writer.toByteArray();
  }

  private static void rejects(String diagnostic, Probe probe) throws Exception {
    try {
      probe.run();
    } catch (IllegalStateException failure) {
      if (failure.getMessage().contains(diagnostic)) {
        return;
      }
      throw failure;
    }
    throw new AssertionError("expected rejection for " + diagnostic);
  }

  private interface Probe {
    void run() throws Exception;
  }
}

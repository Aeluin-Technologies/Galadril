package galadril.quality;

import java.nio.file.Path;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import javax.xml.parsers.DocumentBuilderFactory;
import org.objectweb.asm.Opcodes;
import org.w3c.dom.Element;

/** Decision rules shared by the live campaigns and their negative controls. */
final class Evidence {
  record Source(String filename, Set<Integer> lines) {
    Source {
      lines = Set.copyOf(lines);
    }
  }

  record Method(String owner, String name, String descriptor) {}

  record Mutation(Method method, String mutator) {}

  static void requireBaseline(Set<Mutation> killed) {
    String mutators = "org.pitest.mutationtest.engine.gregor.mutators.";
    var arithmetic = new Method("galadril.intake.domain.RowCount", "batches", "()I");
    var planning = new Method("galadril.intake.application.PreviewBatches", "plan",
        "(Ljava/lang/Integer;)Lgaladril/intake/application/Preview;");
    String publication = "Lgaladril/intake/domain/Publication;";
    String outcome = "Lgaladril/intake/application/Outcome;";
    String ingestion = "galadril.intake.application.Ingest";
    var sameRoute = new Method("galadril.intake.domain.Publication", "sameRoute", "(" + publication + ")Z");
    var frame = new Method("galadril.intake.domain.Delivery$Companion", "parse",
        "(" + publication + "Ljava/lang/String;Ljava/lang/String;[B[B)Lgaladril/intake/domain/Delivery;");
    var confirm = new Method(ingestion, "confirm",
        "(" + publication + "Lgaladril/intake/application/Phase;)" + outcome);
    var deliver = new Method(ingestion, "deliver", "(" + publication + "I)" + outcome);
    String negate = mutators + "NegateConditionalsMutator";
    var required = new HashSet<>(Set.of(
        new Mutation(arithmetic, mutators + "MathMutator"),
        new Mutation(planning, negate),
        new Mutation(sameRoute, negate),
        new Mutation(frame, negate),
        new Mutation(confirm, negate),
        new Mutation(deliver, negate),
        new Mutation(deliver, mutators + "MathMutator"),
        new Mutation(deliver, mutators + "ConditionalsBoundaryMutator")));
    required.removeAll(killed);
    if (!required.isEmpty()) {
      throw new IllegalStateException("missing baseline mutations " + required);
    }
  }

  static boolean bridge(int flags) {
    int bridge = Opcodes.ACC_BRIDGE | Opcodes.ACC_SYNTHETIC;
    return (flags & bridge) == bridge;
  }

  static double score(int complexity, int hits, int total) {
    if (complexity < 1 || total < 1 || hits < 0 || hits > total) {
      throw new IllegalStateException("missing measurement");
    }
    return complexity + (double) complexity * complexity * Math.pow(1.0 - (double) hits / total, 3);
  }

  static void checkScore(double score) {
    if (!Double.isFinite(score) || score > 30) {
      throw new IllegalStateException("high CRAP " + score);
    }
  }

  static Set<Mutation> checkMutations(Path xml, Map<Method, Source> methods) throws Exception {
    var killed = new HashSet<Mutation>();
    var factory = DocumentBuilderFactory.newInstance();
    factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
    var root = factory.newDocumentBuilder().parse(xml.toFile()).getDocumentElement();
    var mutations = root.getElementsByTagName("mutation");
    if (!root.getTagName().equals("mutations") || mutations.getLength() == 0) {
      throw new IllegalStateException("empty campaign");
    }
    var failures = new java.util.ArrayList<String>();
    for (int i = 0; i < mutations.getLength(); i++) {
      var mutation = (Element) mutations.item(i);
      var method = new Method(field(mutation, "mutatedClass"), field(mutation, "mutatedMethod"),
          field(mutation, "methodDescription"));
      var source = methods.get(method);
      int line = Integer.parseInt(field(mutation, "lineNumber"));
      if (source == null || !source.filename().equals(field(mutation, "sourceFile"))
          || !source.lines().contains(line)) {
        throw new IllegalStateException("source identity mismatch " + method + ":" + line);
      }
      String status = mutation.getAttribute("status");
      System.out.printf("%s %s:%d %s %s%n", status, source.filename(), line, method,
          field(mutation, "mutator"));
      if (!"KILLED".equals(status) || !"true".equals(mutation.getAttribute("detected"))) {
        var description = mutation.getElementsByTagName("description");
        failures.add(status + " " + method + ":" + line + " "
            + (description.getLength() == 1 ? description.item(0).getTextContent() : ""));
        continue;
      }
      field(mutation, "killingTest");
      killed.add(new Mutation(method, field(mutation, "mutator")));
    }
    if (!failures.isEmpty()) {
      throw new IllegalStateException("mutation was not killed " + failures);
    }
    return Set.copyOf(killed);
  }

  private static String field(Element mutation, String name) {
    var fields = mutation.getElementsByTagName(name);
    if (fields.getLength() != 1 || fields.item(0).getTextContent().isBlank()) {
      throw new IllegalStateException("missing or ambiguous PIT field " + name);
    }
    return fields.item(0).getTextContent();
  }
}

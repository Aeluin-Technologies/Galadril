package galadril.quality;

import java.util.Arrays;
import java.util.List;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.Type;
import org.objectweb.asm.tree.AbstractInsnNode;
import org.objectweb.asm.tree.FieldInsnNode;
import org.objectweb.asm.tree.MethodInsnNode;
import org.objectweb.asm.tree.MethodNode;
import org.objectweb.asm.tree.TypeInsnNode;
import org.objectweb.asm.tree.VarInsnNode;

/** Recognizes only complete, straight-line Kotlin initialization sequences without user logic. */
final class Initializers {
  private static final String MARKER = "Lkotlin/jvm/internal/DefaultConstructorMarker;";

  static boolean trivial(String owner, boolean singleton, MethodNode method) {
    if ((!method.name.equals("<init>") && !method.name.equals("<clinit>"))
        || !method.tryCatchBlocks.isEmpty()) {
      return false;
    }
    var code = Arrays.stream(method.instructions.toArray())
        .filter(instruction -> instruction.getOpcode() >= 0)
        .toList();
    if (code.isEmpty() || code.getLast().getOpcode() != Opcodes.RETURN) {
      return false;
    }
    if (method.name.equals("<clinit>")) {
      return singleton && method.desc.equals("()V") && allocation(owner, code);
    }
    if (!load(code.getFirst(), Opcodes.ALOAD, 0)) {
      return false;
    }
    if (method.desc.equals("()V")) {
      return (singleton || owner.endsWith("$Companion"))
          && (method.access & Opcodes.ACC_PRIVATE) != 0
          && code.size() == 3 && invokes(code.get(1), "java/lang/Object", "()V");
    }
    if ((method.access & Opcodes.ACC_SYNTHETIC) == 0 || !method.desc.endsWith(MARKER + ")V")) {
      return false;
    }

    // Only the marker may be dropped. A mask, default expression or branch must be measured.
    var arguments = Type.getArgumentTypes(method.desc);
    if (code.size() != arguments.length + 2) {
      return false;
    }
    int slot = 1;
    for (int i = 0; i < arguments.length - 1; i++) {
      if (!load(code.get(i + 1), arguments[i].getOpcode(Opcodes.ILOAD), slot)) {
        return false;
      }
      slot += arguments[i].getSize();
    }
    String target = method.desc.substring(0, method.desc.length() - MARKER.length() - 2) + ")V";
    return invokes(code.get(arguments.length), owner, target);
  }

  private static boolean allocation(String owner, List<AbstractInsnNode> code) {
    boolean companion = code.size() == 6;
    String type = companion ? owner + "$Companion" : owner;
    return (companion || code.size() == 5)
        && code.getFirst() instanceof TypeInsnNode creation && creation.getOpcode() == Opcodes.NEW
        && creation.desc.equals(type) && code.get(1).getOpcode() == Opcodes.DUP
        && (!companion || code.get(2).getOpcode() == Opcodes.ACONST_NULL)
        && invokes(code.get(code.size() - 3), type, companion ? "(" + MARKER + ")V" : "()V")
        && code.get(code.size() - 2) instanceof FieldInsnNode field
        && field.getOpcode() == Opcodes.PUTSTATIC && field.owner.equals(owner)
        && field.name.equals(companion ? "Companion" : "INSTANCE") && field.desc.equals("L" + type + ";");
  }

  private static boolean load(AbstractInsnNode instruction, int opcode, int slot) {
    return instruction instanceof VarInsnNode variable
        && variable.getOpcode() == opcode && variable.var == slot;
  }

  private static boolean invokes(AbstractInsnNode instruction, String owner, String descriptor) {
    return instruction instanceof MethodInsnNode call && call.getOpcode() == Opcodes.INVOKESPECIAL
        && call.owner.equals(owner) && call.name.equals("<init>") && call.desc.equals(descriptor);
  }
}

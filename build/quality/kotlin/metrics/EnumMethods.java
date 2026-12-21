package galadril.quality;

import java.util.Arrays;
import java.util.List;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.Type;
import org.objectweb.asm.tree.AbstractInsnNode;
import org.objectweb.asm.tree.FieldInsnNode;
import org.objectweb.asm.tree.IntInsnNode;
import org.objectweb.asm.tree.LdcInsnNode;
import org.objectweb.asm.tree.MethodInsnNode;
import org.objectweb.asm.tree.MethodNode;
import org.objectweb.asm.tree.TypeInsnNode;
import org.objectweb.asm.tree.VarInsnNode;

/** Matches Kotlin enum plumbing by signature, owner and complete bytecode sequence. */
final class EnumMethods {
  private static final String ENTRIES = "Lkotlin/enums/EnumEntries;";

  static boolean generated(String owner, List<String> constants, MethodNode method, boolean lineFree) {
    if (!method.tryCatchBlocks.isEmpty()) {
      return false;
    }
    var code = Arrays.stream(method.instructions.toArray())
        .filter(instruction -> instruction.getOpcode() >= 0)
        .toList();
    if (method.name.equals("<init>")) {
      return forwardingConstructor(method, code);
    }
    if (!lineFree || (method.access & Opcodes.ACC_STATIC) == 0) {
      return false;
    }
    String type = "L" + owner + ";";
    String array = "[" + type;
    if (code.isEmpty() || code.getLast().getOpcode() != Opcodes.ARETURN) {
      return false;
    }
    return switch (method.name) {
      case "values" -> method.desc.equals("()" + array) && code.size() == 4
          && field(code.getFirst(), owner, "$VALUES", array)
          && code.get(1) instanceof MethodInsnNode clone && clone.getOpcode() == Opcodes.INVOKEVIRTUAL
          && clone.owner.equals("java/lang/Object") && clone.name.equals("clone")
          && clone.desc.equals("()Ljava/lang/Object;")
          && typeInstruction(code.get(2), Opcodes.CHECKCAST, array);
      case "valueOf" -> method.desc.equals("(Ljava/lang/String;)" + type) && code.size() == 5
          && code.getFirst() instanceof LdcInsnNode token && token.cst.equals(Type.getObjectType(owner))
          && code.get(1) instanceof VarInsnNode input && input.getOpcode() == Opcodes.ALOAD && input.var == 0
          && code.get(2) instanceof MethodInsnNode call && call.getOpcode() == Opcodes.INVOKESTATIC
          && call.owner.equals("java/lang/Enum") && call.name.equals("valueOf")
          && call.desc.equals("(Ljava/lang/Class;Ljava/lang/String;)Ljava/lang/Enum;")
          && typeInstruction(code.get(3), Opcodes.CHECKCAST, owner);
      case "getEntries" -> method.desc.equals("()" + ENTRIES) && code.size() == 2
          && field(code.getFirst(), owner, "$ENTRIES", ENTRIES);
      case "$values" -> method.desc.equals("()" + array)
          && (method.access & Opcodes.ACC_SYNTHETIC) != 0 && buildArray(code, owner, constants);
      default -> false;
    };
  }

  private static boolean typeInstruction(AbstractInsnNode instruction, int opcode, String target) {
    return instruction instanceof TypeInsnNode type && type.getOpcode() == opcode
        && type.desc.equals(target);
  }

  private static boolean field(AbstractInsnNode instruction, String owner, String name, String desc) {
    return instruction instanceof FieldInsnNode field && field.getOpcode() == Opcodes.GETSTATIC
        && field.owner.equals(owner) && field.name.equals(name) && field.desc.equals(desc);
  }

  private static boolean constant(AbstractInsnNode instruction, int value) {
    return value <= 5 ? instruction.getOpcode() == Opcodes.ICONST_0 + value
        : instruction instanceof IntInsnNode integer && integer.operand == value
            && (integer.getOpcode() == Opcodes.BIPUSH || integer.getOpcode() == Opcodes.SIPUSH);
  }

  // JaCoCo filters this exact constructor despite Kotlin assigning it the declaration line.
  private static boolean forwardingConstructor(MethodNode method, List<AbstractInsnNode> code) {
    return method.access == Opcodes.ACC_PRIVATE && method.desc.equals("(Ljava/lang/String;I)V")
        && code.size() == 5 && slot(code.getFirst(), Opcodes.ALOAD, 0)
        && slot(code.get(1), Opcodes.ALOAD, 1) && slot(code.get(2), Opcodes.ILOAD, 2)
        && code.get(3) instanceof MethodInsnNode call && call.getOpcode() == Opcodes.INVOKESPECIAL
        && call.owner.equals("java/lang/Enum") && call.name.equals("<init>")
        && call.desc.equals(method.desc) && !call.itf && code.getLast().getOpcode() == Opcodes.RETURN;
  }

  private static boolean slot(AbstractInsnNode instruction, int opcode, int index) {
    return instruction instanceof VarInsnNode local && local.getOpcode() == opcode && local.var == index;
  }

  private static boolean buildArray(List<AbstractInsnNode> code, String owner, List<String> constants) {
    if (code.size() != 5 + 4 * constants.size() || !constant(code.getFirst(), constants.size())
        || !typeInstruction(code.get(1), Opcodes.ANEWARRAY, owner)
        || !slot(code.get(2), Opcodes.ASTORE, 0)
        || !slot(code.get(code.size() - 2), Opcodes.ALOAD, 0)) {
      return false;
    }
    for (int i = 0; i < constants.size(); i++) {
      int offset = 3 + i * 4;
      if (!slot(code.get(offset), Opcodes.ALOAD, 0) || !constant(code.get(offset + 1), i)
          || !field(code.get(offset + 2), owner, constants.get(i), "L" + owner + ";")
          || code.get(offset + 3).getOpcode() != Opcodes.AASTORE) {
        return false;
      }
    }
    return true;
  }
}

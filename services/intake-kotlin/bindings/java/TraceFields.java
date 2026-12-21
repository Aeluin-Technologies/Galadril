package galadril.bindings;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.regex.Pattern;

/** Only bounded ASCII W3C carriers cross the pipe. An invalid pair clears prior context. */
public record TraceFields(String parent, String state) {
    static final int MAX_BYTES = 8 + 55 + 512;
    static final TraceFields EMPTY = new TraceFields("", "");
    private static final Pattern VERSION_ZERO = Pattern.compile(
            "00-(?!0{32})[0-9a-f]{32}-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}");
    private static final Pattern MEMBER = Pattern.compile(
            "([a-z][a-z0-9_*/-]{0,255}|[a-z0-9][a-z0-9_*/-]{0,240}@[a-z][a-z0-9_*/-]{0,13})"
                    + "=[\\x20-\\x7e&&[^,=]]{1,256}");

    /** Validates both fields before delegation to the managed tracer or the private binding. */
    public static TraceFields accept(String parent, String state) {
        if (parent == null || parent.length() != 55 || !VERSION_ZERO.matcher(parent).matches()) {
            return EMPTY;
        }
        if (state == null || state.isEmpty()) return new TraceFields(parent, "");
        if (state.length() > 512) return EMPTY;
        for (int i = 0; i < state.length(); i++) {
            char c = state.charAt(i);
            if ((c < ' ' && c != '\t') || c > '~') return EMPTY;
        }
        var keys = new HashSet<String>();
        for (String item : state.split(",", -1)) {
            var match = MEMBER.matcher(item.strip());
            if (!match.matches() || !keys.add(match.group(1)) || keys.size() > 32) return EMPTY;
        }
        return new TraceFields(parent, state);
    }

    /** A trace identifier must never appear in a diagnostic. */
    @Override public String toString() { return "TraceFields"; }

    byte[] encode() {
        byte[] first = parent.getBytes(StandardCharsets.UTF_8);
        byte[] second = state.getBytes(StandardCharsets.UTF_8);
        return ByteBuffer.allocate(8 + first.length + second.length)
                .putInt(first.length).put(first).putInt(second.length).put(second).array();
    }
}

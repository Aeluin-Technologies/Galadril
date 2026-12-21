package galadril.bindings;

import static galadril.bindings.Channel.*;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;

/** Private version-one binary ABI. Only one request may be outstanding. */
final class Frames {
    private static final int PREFIX = 0x49420100;
    private static final int LIMIT = 1 << 20;
    private static final byte[] EMPTY = new byte[0];

    private Frames() {}

    static byte[] ownRequest(boolean probe, int op, byte[] request) throws IOException {
        if (request == null || request.length > LIMIT || probe != (op == PROBE)
                || !validLength(op, request.length)) {
            throw new IOException("Invalid binding request");
        }
        if (op == PARENT) {
            var input = new DataInputStream(new ByteArrayInputStream(request));
            var trace = TraceFields.accept(text(input), text(input));
            if (input.available() != 0) throw new IOException("Invalid trace framing");
            return trace.encode();
        }
        // A cancelled worker can still be unwinding when its caller reuses the buffer.
        return request.length == 0 ? EMPTY : request.clone();
    }

    static Reply exchange(Process child, int op, byte[] request) throws IOException {
        var output = new DataOutputStream(child.getOutputStream());
        output.writeInt(PREFIX | op);
        output.writeInt(request.length);
        output.write(request);
        output.flush();

        var input = new DataInputStream(child.getInputStream());
        if (input.readInt() != (PREFIX | op)) throw new IOException("Binding version mismatch");
        int status = input.readUnsignedByte();
        int length = input.readInt();
        if (length < 0 || length > LIMIT || (status != OK && length != 0)
                || !validStatus(op, status)) {
            throw new IOException("Invalid binding reply");
        }

        byte[] frame = new byte[length];
        input.readFully(frame);
        var body = new DataInputStream(new ByteArrayInputStream(frame));
        var result = decode(op, status, body);
        if (body.available() != 0) throw new IOException("Unexpected trailing data");
        return result;
    }

    private static boolean validLength(int op, int size) {
        return switch (op) {
            case OPEN, PROBE -> size > 0;
            case INSPECT -> size == Integer.BYTES;
            case PARENT -> size >= 8 && size <= TraceFields.MAX_BYTES;
            case CONFIG, READ, PUBLISH, REJECTED, PUBLISHED, RESOLVE, PREPARE, NEXT,
                    SETTLED, FAILED -> size == 0;
            default -> false;
        };
    }

    private static boolean validStatus(int op, int status) {
        return switch (status) {
            case OK, UNAVAILABLE -> true;
            case ABSENT -> op >= INSPECT && op <= PUBLISHED;
            case INVALID -> op == PREPARE;
            default -> false;
        };
    }

    private static Reply decode(int op, int status, DataInputStream body) throws IOException {
        int count = 0;
        String tenant = "", pipeline = "", revision = "", source = "", topic = "", key = "";
        String brokers = "", group = "", notifications = "";
        var trace = TraceFields.EMPTY;
        byte[] value = EMPTY, mac = EMPTY;
        if (status == OK) {
            switch (op) {
                case CONFIG -> {
                    brokers = text(body);
                    group = text(body);
                    notifications = text(body);
                }
                case OPEN, PREPARE -> {
                    count = body.readInt();
                    if (count < 0) throw new IOException("Unrepresentable binding count");
                }
                case INSPECT -> tenant = text(body);
                case READ, PUBLISH, REJECTED, PUBLISHED, RESOLVE, NEXT -> {
                    tenant = text(body);
                    pipeline = text(body);
                    revision = text(body);
                    source = text(body);
                    if (op == NEXT) {
                        topic = text(body);
                        key = text(body);
                        value = field(body);
                        mac = field(body);
                        trace = TraceFields.accept(text(body), text(body));
                    }
                }
                case PROBE, PARENT, SETTLED, FAILED -> { }
                default -> throw new IOException("Unknown binding operation");
            }
        }
        return new Reply(status, count, tenant, pipeline, revision, source, topic, key,
                value, mac, brokers, group, notifications, trace.parent(), trace.state());
    }

    private static byte[] field(DataInputStream body) throws IOException {
        int size = body.readInt();
        // This stream always wraps the in-memory, bounded frame.
        if (size < 0 || size > body.available()) throw new IOException("Invalid field length");
        byte[] bytes = new byte[size];
        body.readFully(bytes);
        return bytes;
    }

    private static String text(DataInputStream body) throws IOException {
        return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(field(body))).toString();
    }
}

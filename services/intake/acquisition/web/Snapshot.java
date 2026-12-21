package galadril.acquisition;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.http.WebSocket;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;

/** Accumulate one HTTP body or one possibly fragmented WebSocket message under a shared quota. */
final class Snapshot implements WebSocket.Listener {
    private final int limit;
    private final ByteArrayOutputStream data = new ByteArrayOutputStream();
    private final CompletableFuture<byte[]> result = new CompletableFuture<>();

    Snapshot(int limit) {
        this.limit = limit;
    }

    CompletableFuture<byte[]> result() {
        return result;
    }

    void fail(IOException error) {
        result.completeExceptionally(error);
    }

    boolean append(ByteBuffer fragment) {
        if (result.isDone()) return false;
        int length = fragment.remaining();
        if (length > limit - data.size()) {
            fail(new Rejected());
            return false;
        }
        if (fragment.hasArray()) {
            data.write(fragment.array(), fragment.arrayOffset() + fragment.position(), length);
            fragment.position(fragment.limit());
        } else {
            byte[] copy = new byte[length];
            fragment.get(copy);
            data.writeBytes(copy);
        }
        return true;
    }

    void finish() {
        if (result.isDone()) return;
        if (data.size() == 0) fail(new Absent());
        else result.complete(data.toByteArray());
    }

    @Override public CompletionStage<?> onBinary(WebSocket socket, ByteBuffer bytes, boolean last) {
        if (append(bytes)) {
            if (last) finish();
            else socket.request(1);
        }
        return null;
    }

    @Override public CompletionStage<?> onText(WebSocket socket, CharSequence text, boolean last) {
        if (text.length() > limit - data.size()) {
            fail(new Rejected());
            return null;
        }
        return onBinary(socket, StandardCharsets.UTF_8.encode(text.toString()), last);
    }

    @Override public CompletionStage<?> onClose(WebSocket socket, int code, String reason) {
        if (code == WebSocket.NORMAL_CLOSURE && data.size() == 0) fail(new Absent());
        else fail(new IOException("message interrupted"));
        return null;
    }

    @Override public void onError(WebSocket socket, Throwable error) {
        fail(new IOException("stream unavailable"));
    }
}

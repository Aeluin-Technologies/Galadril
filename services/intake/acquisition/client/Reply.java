package galadril.acquisition;

import java.io.IOException;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;

/** Applies a hard response limit even when the server omits Content-Length. */
final class Reply implements HttpResponse.BodySubscriber<byte[]> {
    private final CompletableFuture<byte[]> body = new CompletableFuture<>();
    private final ByteBuffer buffer;
    private Flow.Subscription source;

    Reply(HttpResponse.ResponseInfo info, int capacity) {
        buffer = ByteBuffer.allocate(capacity);
        if (info.statusCode() != 200 || info.headers().firstValue("Content-Encoding").isPresent()
                || info.headers().allValues("x-acquisition-proof").size() != 1
                || info.headers().map().keySet().stream().anyMatch(Reply::unknown)) {
            body.completeExceptionally(new IOException("unexpected acquisition reply"));
        }
    }

    private static boolean unknown(String name) {
        return name.regionMatches(true, 0, "x-acquisition-", 0, "x-acquisition-".length())
                && !name.equalsIgnoreCase("x-acquisition-proof");
    }

    @Override public CompletionStage<byte[]> getBody() {
        return body;
    }

    @Override public void onSubscribe(Flow.Subscription subscription) {
        source = subscription;
        if (body.isDone()) source.cancel();
        else source.request(1);
    }

    @Override public void onNext(List<ByteBuffer> buffers) {
        for (var bytes : buffers) {
            if (bytes.remaining() > buffer.remaining()) {
                body.completeExceptionally(new IOException("oversized acquisition reply"));
                source.cancel();
                return;
            }
            buffer.put(bytes);
        }
        source.request(1);
    }

    @Override public void onError(Throwable error) {
        body.completeExceptionally(new IOException("incomplete acquisition reply"));
    }

    @Override public void onComplete() {
        body.complete(java.util.Arrays.copyOf(buffer.array(), buffer.position()));
    }
}

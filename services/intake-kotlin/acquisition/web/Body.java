package galadril.acquisition;

import java.io.IOException;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.util.List;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;

/** Request one HTTP delivery at a time and stop reading on the first invalid byte or status. */
final class Body implements HttpResponse.BodySubscriber<byte[]> {
    private final Snapshot snapshot;
    private Flow.Subscription subscription;

    Body(int limit) {
        snapshot = new Snapshot(limit);
    }

    static Body select(HttpResponse.ResponseInfo info, int limit) {
        Body body = new Body(limit);
        int status = info.statusCode();
        if (status == 204 || status == 304 || status == 404) {
            body.snapshot.fail(new Absent());
        } else if (status == 408 || status == 429 || status >= 500) {
            body.snapshot.fail(new IOException("upstream unavailable"));
        } else if (status != 200 || info.headers().firstValue("Content-Range").isPresent()
                || !info.headers().allValues("Content-Encoding").stream().allMatch("identity"::equalsIgnoreCase)
                || info.headers().firstValueAsLong("Content-Length").orElse(0) > limit) {
            body.snapshot.fail(new Rejected());
        }
        return body;
    }

    @Override public CompletionStage<byte[]> getBody() {
        return snapshot.result();
    }

    @Override public void onSubscribe(Flow.Subscription value) {
        subscription = value;
        if (snapshot.result().isDone()) value.cancel();
        else value.request(1);
    }

    @Override public void onNext(List<ByteBuffer> buffers) {
        for (ByteBuffer buffer : buffers) {
            if (!snapshot.append(buffer)) {
                subscription.cancel();
                return;
            }
        }
        subscription.request(1);
    }

    @Override public void onComplete() {
        snapshot.finish();
    }

    @Override public void onError(Throwable error) {
        snapshot.fail(new IOException("incomplete response"));
    }
}

package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import org.eclipse.paho.mqttv5.client.IMqttMessageListener;
import org.eclipse.paho.mqttv5.client.MqttClient;
import org.eclipse.paho.mqttv5.client.MqttConnectionOptions;
import org.eclipse.paho.mqttv5.client.persist.MemoryPersistence;
import org.eclipse.paho.mqttv5.common.MqttException;
import org.eclipse.paho.mqttv5.common.MqttMessage;
import org.eclipse.paho.mqttv5.common.MqttSubscription;

/** One retained MQTT 5 snapshot. No durable session, wildcard, automatic reconnect or publish API. */
final class MqttSnapshot {
    private static final long HEADER_BUDGET = 2048;

    private MqttSnapshot() {}

    static Observation read(Job job, Endpoint endpoint) throws IOException {
        boolean local = endpoint.host().equals("127.0.0.1");
        if (endpoint.path().equals("/") || endpoint.username().isEmpty() != endpoint.credential().isEmpty()
                || (local && !endpoint.credential().isEmpty())) {
            throw new Rejected();
        }
        long deadline = System.nanoTime() + Duration.ofMillis(endpoint.timeoutMillis()).toNanos();
        String address = (local ? "tcp://" : "ssl://") + endpoint.host() + ":" + endpoint.port();
        try {
            // Paho runs the receiver, sender and callback alongside connection setup or ping.
            var workers = new ScheduledThreadPoolExecutor(4);
            workers.setExecuteExistingDelayedTasksAfterShutdownPolicy(false);
            var client = new MqttClient(address, UUID.randomUUID().toString(), new MemoryPersistence(), workers);
            try {
                client.setManualAcks(true);
                client.setTimeToWait(remainingMillis(deadline));
                client.connect(options(job, endpoint));
                return retained(client, endpoint.path().substring(1), job, deadline);
            } finally {
                stop(client, workers);
            }
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
            throw new IOException("interrupted");
        } catch (MqttException | IllegalArgumentException failed) {
            if (failed.getCause() instanceof InterruptedException) Thread.currentThread().interrupt();
            throw new IOException("subscription unavailable");
        }
    }

    private static void stop(MqttClient client, ScheduledThreadPoolExecutor workers)
            throws InterruptedException, IOException, MqttException {
        try {
            client.disconnectForcibly(0, 100, false);
        } finally {
            // SUBACK wakes subscribe() before the receiver releases the packet id.
            // Forced disconnect alone does not join that receiver in Paho 1.2.5.
            workers.shutdown();
            try {
                if (!workers.awaitTermination(1, TimeUnit.SECONDS)) {
                    throw new IOException("subscription shutdown deadline");
                }
                client.close(true);
            } finally {
                if (!workers.isTerminated()) workers.shutdownNow();
            }
        }
    }

    private static MqttConnectionOptions options(Job job, Endpoint endpoint) {
        var options = new MqttConnectionOptions();
        options.setCleanStart(true);
        options.setSessionExpiryInterval(0L);
        options.setAutomaticReconnect(false);
        options.setHttpsHostnameVerificationEnabled(true);
        options.setConnectionTimeout(Math.ceilDiv(endpoint.timeoutMillis(), 1000));
        options.setExecutorServiceTimeout(1);
        options.setReceiveMaximum(1);
        options.setMaximumPacketSize(job.maxBytes() + HEADER_BUDGET);
        options.setTopicAliasMaximum(0);
        options.setRequestProblemInfo(false);
        if (!endpoint.username().isEmpty()) {
            options.setUserName(endpoint.username());
            options.setPassword(endpoint.credential().getBytes(StandardCharsets.US_ASCII));
        }
        return options;
    }

    private static long remainingMillis(long deadline) throws IOException {
        long left = deadline - System.nanoTime();
        if (left <= 0) throw new IOException("subscription deadline");
        return Math.ceilDiv(left, 1_000_000L);
    }

    private static Observation retained(MqttClient client, String topic, Job job, long deadline)
            throws IOException, MqttException, InterruptedException {
        var queue = new ArrayBlockingQueue<MqttMessage>(1);
        client.setTimeToWait(remainingMillis(deadline));
        IMqttMessageListener receive = (name, message) -> {
            if (topic.equals(name) && message.isRetained()) queue.offer(message);
        };
        // Paho 1.2.5's string overload recursively delegates to itself.
        var subscription = client.subscribe(new MqttSubscription[]{new MqttSubscription(topic, 0)},
                new IMqttMessageListener[]{receive});
        int[] granted = subscription.getGrantedQos();
        if (granted.length != 1 || granted[0] != 0) throw new Rejected();
        var message = queue.poll(remainingMillis(deadline), TimeUnit.MILLISECONDS);
        if (message == null) {
            if (!client.isConnected()) throw new IOException("subscription interrupted");
            throw new Absent();
        }
        if (message.getQos() != 0) throw new Rejected();
        return Samples.of(job, message.getPayload());
    }
}

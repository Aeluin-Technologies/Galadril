package galadril.acquisition;

import java.io.IOException;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.KafkaException;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.InterruptException;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;

/** Latest visible value in a bounded partition suffix. Never joins or advances a group. */
final class KafkaSnapshot {
    private static final Pattern PATH = Pattern.compile("/(?!__)([a-zA-Z0-9._-]{1,249})/(0|[1-9][0-9]{0,9})");
    private static final int SUFFIX = 16;

    private KafkaSnapshot() {}

    static Observation read(Job job, Endpoint endpoint) throws IOException {
        var path = PATH.matcher(endpoint.path());
        if (!path.matches() || !endpoint.username().isEmpty() || !endpoint.credential().isEmpty()) {
            throw new Rejected();
        }
        long partition = Long.parseLong(path.group(2));
        if (partition > Integer.MAX_VALUE) throw new Rejected();
        var target = new TopicPartition(path.group(1), Math.toIntExact(partition));
        long deadline = System.nanoTime() + Duration.ofMillis(endpoint.timeoutMillis()).toNanos();
        try {
            var consumer = new KafkaConsumer<>(settings(job, endpoint),
                    new ByteArrayDeserializer(), new ByteArrayDeserializer());
            try {
                return latest(job, consumer, target, deadline);
            } finally {
                consumer.close(Duration.ZERO);
            }
        } catch (InterruptException interrupted) {
            Thread.currentThread().interrupt();
            throw new IOException("interrupted");
        } catch (KafkaException | IllegalArgumentException failed) {
            throw new IOException("broker unavailable");
        }
    }

    private static Map<String, Object> settings(Job job, Endpoint endpoint) {
        return Map.ofEntries(
                Map.entry(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, endpoint.host() + ":" + endpoint.port()),
                Map.entry("security.protocol", endpoint.host().equals("127.0.0.1") ? "PLAINTEXT" : "SSL"),
                Map.entry("ssl.endpoint.identification.algorithm", "https"),
                Map.entry(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false),
                Map.entry(ConsumerConfig.ALLOW_AUTO_CREATE_TOPICS_CONFIG, false),
                Map.entry(ConsumerConfig.ENABLE_METRICS_PUSH_CONFIG, false),
                Map.entry(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "none"),
                Map.entry(ConsumerConfig.ISOLATION_LEVEL_CONFIG, "read_committed"),
                Map.entry(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, 1),
                Map.entry(ConsumerConfig.MAX_PARTITION_FETCH_BYTES_CONFIG, job.maxBytes()),
                Map.entry(ConsumerConfig.FETCH_MAX_BYTES_CONFIG, job.maxBytes()),
                Map.entry(ConsumerConfig.DEFAULT_API_TIMEOUT_MS_CONFIG, endpoint.timeoutMillis()),
                Map.entry(ConsumerConfig.REQUEST_TIMEOUT_MS_CONFIG, endpoint.timeoutMillis()));
    }

    private static Duration remaining(long deadline) throws IOException {
        long left = deadline - System.nanoTime();
        if (left <= 0) throw new IOException("broker deadline");
        return Duration.ofNanos(left);
    }

    private static Observation latest(Job job, KafkaConsumer<byte[], byte[]> consumer,
            TopicPartition target, long deadline) throws IOException {
        var partitions = List.of(target);
        consumer.assign(partitions);
        long first = consumer.beginningOffsets(partitions, remaining(deadline)).get(target);
        long end = consumer.endOffsets(partitions, remaining(deadline)).get(target);
        if (first == end) throw new Absent();
        if (first < 0 || first > end) throw new IOException("partition changed");
        consumer.seek(target, Math.max(first, end - SUFFIX));
        byte[] value = null;
        while (consumer.position(target, remaining(deadline)) < end) {
            var records = consumer.poll(remaining(deadline));
            for (var record : records.records(target)) {
                if (record.offset() >= end) break;
                value = record.value();
                if (value != null && value.length > job.maxBytes()) throw new Rejected();
            }
        }
        if (value == null) throw new Absent();
        return Samples.of(job, value);
    }
}

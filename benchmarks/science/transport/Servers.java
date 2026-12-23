package galadril.acquisition;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.apache.camel.impl.DefaultCamelContext;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.ByteArraySerializer;

/** Disposable peers. Provisioning and publication stay outside the production reader. */
public final class Servers {
    private Servers() {}

    private static void trust() throws Exception {
        var store = KeyStore.getInstance("PKCS12");
        store.load(null);
        try (var in = Files.newInputStream(Path.of("server.crt"));
             var out = Files.newOutputStream(Path.of("trust"), StandardOpenOption.CREATE_NEW)) {
            store.setCertificateEntry("fixture", CertificateFactory.getInstance("X.509").generateCertificate(in));
            store.store(out, "changeit".toCharArray());
        }
    }

    private static void publish(byte[] payload) throws Exception {
        Map<String, Object> options = Map.of(
                "bootstrap.servers", "127.0.0.1:19092",
                "max.block.ms", 10000,
                "request.timeout.ms", 5000,
                "delivery.timeout.ms", 10000,
                "enable.metrics.push", false,
                "acks", "all");
        var producer = new KafkaProducer<>(options, new ByteArraySerializer(), new ByteArraySerializer());
        try {
            producer.send(new ProducerRecord<>("snapshot", 0, null, payload)).get(12, TimeUnit.SECONDS);
        } finally {
            producer.close(Duration.ofSeconds(3));
        }
    }

    /** Pin the disposable certificate or exercise one observation across three services. */
    public static void main(String[] args) throws Exception {
        if (args.length == 1 && args[0].equals("--trust")) {
            trust();
            return;
        }
        if (args.length != 0) throw new IllegalArgumentException("unexpected options");
        byte[] payload = System.in.readNBytes(524289);
        if (payload.length < 1 || payload.length > 524288) throw new IOException("invalid snapshot size");
        String password = Files.readString(Path.of("password"));
        String key = Files.readString(Path.of("current.pub")).split(" ")[1];
        if (!password.matches("[a-f0-9]{48}") || !key.matches("[A-Za-z0-9+/]{68}")) {
            throw new IOException("invalid operator fixture");
        }
        publish(payload);
        try (var context = new DefaultCamelContext()) {
            context.start();
            Replay.dispatch(context, payload, "sql", 15432, "/postgres", password);
            Replay.dispatch(context, payload, "sftp", 10022, "/data/item", key + ":" + password);
            Replay.dispatch(context, payload, "kafka", 19092, "/snapshot/0", "");
        }
    }
}

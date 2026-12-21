package galadril.acquisition;

import java.io.IOException;
import java.net.SocketTimeoutException;

/** Isolated receive-only sidecars and HTTP collector snapshots. No device command interface. */
public final class Industrial {
    private Industrial() {}

    /**
     * Read a single leased sample. Only the operator profile selects a network destination.
     * Snapshot adapters bind the collector's channel and measured operation before hashing.
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (job.token().isEmpty() || !job.family().equals("industrial")
                || !job.driver().equals(endpoint.driver())) throw new Rejected();
        if (IndustrialSnapshot.supports(job.driver())) {
            Job bounded = new Job(job.id(), job.version(), job.connection(), job.selection(), job.driver(),
                    job.token(), job.probe(), Math.min(IndustrialSnapshot.LIMIT, job.maxBytes()), job.family());
            byte[] content = Web.get(bounded, endpoint);
            IndustrialSnapshot.validate(job, content);
            return Samples.of(job, content);
        }
        if (!endpoint.host().equals("127.0.0.1") || endpoint.port() < 1024
                || !endpoint.username().isEmpty() || !endpoint.credential().isEmpty()) throw new Rejected();
        return Samples.of(job, receive(job, endpoint));
    }

    private static byte[] receive(Job job, Endpoint endpoint) throws IOException {
        try {
            if (job.driver().equals("tcp") && endpoint.path().equals("/receive")) {
                return Passive.tcp(endpoint.port(), job.maxBytes(), endpoint.timeoutMillis());
            }
            if (job.driver().equals("udp") && endpoint.path().matches("/receive/[1-9][0-9]{3,4}")) {
                int port = Integer.parseInt(endpoint.path().substring("/receive/".length()));
                if (port >= 1024 && port <= 65535 && port != endpoint.port()) {
                    return Passive.udp(endpoint.port(), port, job.maxBytes(), endpoint.timeoutMillis());
                }
            }
        } catch (SocketTimeoutException idle) {
            if (job.driver().equals("udp")) throw new Absent();
            throw new IOException("industrial stream timed out");
        } catch (Passive.InvalidFrame invalid) {
            throw new Rejected();
        } catch (IOException unavailable) {
            throw new IOException("industrial peer unavailable");
        }
        throw new Rejected();
    }
}

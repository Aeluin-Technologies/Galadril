package galadril.acquisition;

import com.jcraft.jsch.JSchException;
import com.jcraft.jsch.SftpException;
import java.io.IOException;
import java.sql.SQLException;
import java.util.regex.Pattern;

/** Read-only snapshot adapters. The caller resolves the exact operator mount for the lease. */
public final class Storage {
    private static final Pattern USER = Pattern.compile("[a-zA-Z0-9._-]{1,63}");

    private Storage() {}

    /**
     * Return a bounded, content-addressed observation without modifying the source.
     * Missing or rejected observations retain their classification. Transport failures
     * lose all provider diagnostics, including causes and suppressed close exceptions.
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (job.token().isEmpty() || !job.driver().equals(endpoint.driver())
                || endpoint.path().equals("/")) throw new Rejected();
        try {
            return Samples.of(job, snapshot(job, endpoint));
        } catch (Absent missing) {
            throw new Absent();
        } catch (Rejected denied) {
            throw new Rejected();
        } catch (JSchException | SftpException | SQLException | IOException | RuntimeException unavailable) {
            throw new IOException("storage unavailable");
        }
    }

    private static byte[] snapshot(Job job, Endpoint endpoint)
            throws IOException, SQLException, JSchException, SftpException {
        if (job.driver().equals("aws2-s3")) {
            if (!endpoint.username().isEmpty() || !endpoint.credential().isEmpty()) throw new Rejected();
            return Web.get(job, endpoint);
        }
        if (!USER.matcher(endpoint.username()).matches() || endpoint.credential().isEmpty()) {
            throw new Rejected();
        }
        return switch (job.driver()) {
            case "sql" -> Postgres.read(job, endpoint);
            case "sftp" -> Sftp.read(job, endpoint);
            default -> throw new Rejected();
        };
    }
}

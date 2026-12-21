package galadril.acquisition;

import java.io.IOException;
import java.sql.SQLException;
import java.util.Properties;
import org.postgresql.Driver;

/** One authorized snapshot row in a tenant-local relation with content of type bytea. */
final class Postgres {
    private static final String QUERY = """
            SELECT CASE WHEN octet_length(content) <= ? THEN content END
            FROM acquisition.snapshots WHERE selection = ? LIMIT 2
            """;

    private Postgres() {}

    static byte[] read(Job job, Endpoint endpoint) throws SQLException, IOException {
        if (!endpoint.path().matches("/[a-z][a-z0-9_]{0,62}")) throw new Rejected();
        String url = "jdbc:postgresql://" + endpoint.host() + ":" + endpoint.port() + endpoint.path();
        int seconds = Math.ceilDiv(endpoint.timeoutMillis(), 1000);
        try (var connection = new Driver().connect(url, options(endpoint, seconds, job.maxBytes()))) {
            if (connection == null || !connection.isReadOnly()) throw new Rejected();
            try (var statement = connection.prepareStatement(QUERY)) {
                statement.setQueryTimeout(seconds);
                statement.setInt(1, job.maxBytes());
                statement.setString(2, job.selection());
                try (var rows = statement.executeQuery()) {
                    if (!rows.next()) throw new Absent();
                    byte[] content = rows.getBytes(1);
                    if (content == null || rows.next()) throw new Rejected();
                    return content;
                }
            }
        }
    }

    private static Properties options(Endpoint endpoint, int seconds, int limit) {
        var settings = new Properties();
        settings.setProperty("user", endpoint.username());
        settings.setProperty("password", endpoint.credential());
        settings.setProperty("readOnly", "true");
        settings.setProperty("readOnlyMode", "always");
        settings.setProperty("sslmode", "verify-full");
        // Use the worker trust store without probing ~/.postgresql for client keys or certificates.
        settings.setProperty("sslfactory", "org.postgresql.ssl.DefaultJavaSSLFactory");
        settings.setProperty("gssEncMode", "disable");
        settings.setProperty("requireAuth", "scram-sha-256");
        settings.setProperty("socketFactory", DirectSockets.class.getName());
        settings.setProperty("connectTimeout", Integer.toString(seconds));
        settings.setProperty("socketTimeout", Integer.toString(seconds));
        settings.setProperty("cancelSignalTimeout", Integer.toString(seconds));
        // Two bytea rows in hexadecimal representation plus framing.
        settings.setProperty("maxResultBuffer", Integer.toString(4 * limit + 1024));
        return settings;
    }
}

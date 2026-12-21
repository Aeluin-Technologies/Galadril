package galadril.acquisition;

import com.jcraft.jsch.ChannelSftp;
import com.jcraft.jsch.JSch;
import com.jcraft.jsch.JSchException;
import com.jcraft.jsch.SftpException;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

/** Password authentication to one pinned SSH host, with no identity files or agent. */
final class Sftp {
    private static final String ALIAS = "pinned-source";

    private Sftp() {}

    static byte[] read(Job job, Endpoint endpoint) throws IOException, JSchException, SftpException {
        SftpAccess access = SftpAccess.parse(endpoint.credential());
        if (access == null) throw new Rejected();
        var client = new JSch();
        String hosts = ALIAS + " ssh-ed25519 " + access.key() + "\n";
        client.setKnownHosts(new ByteArrayInputStream(hosts.getBytes(StandardCharsets.US_ASCII)));
        var session = client.getSession(endpoint.username(), endpoint.host(), endpoint.port());
        session.setHostKeyAlias(ALIAS);
        session.setSocketFactory(new DirectSockets(endpoint.timeoutMillis()));
        session.setConfig("server_host_key", "ssh-ed25519");
        session.setConfig("StrictHostKeyChecking", "yes");
        session.setConfig("PreferredAuthentications", "password");
        session.setPassword(access.password());
        session.setTimeout(endpoint.timeoutMillis());
        try {
            session.connect(endpoint.timeoutMillis());
            var channel = session.openChannel("sftp");
            try {
                if (!(channel instanceof ChannelSftp sftp)) throw new Rejected();
                sftp.connect(endpoint.timeoutMillis());
                return file(sftp, endpoint.path(), job.maxBytes());
            } finally {
                channel.disconnect();
            }
        } catch (SftpException failure) {
            if (failure.id == ChannelSftp.SSH_FX_NO_SUCH_FILE) throw new Absent();
            throw failure;
        } finally {
            session.disconnect();
        }
    }

    private static byte[] file(ChannelSftp server, String path, int limit) throws SftpException, IOException {
        var before = server.lstat(path);
        if (!before.isReg() || before.getSize() < 0 || before.getSize() > limit
                || !path.equals(server.realpath(path))) throw new Rejected();

        byte[] content;
        try (var stream = server.get(path)) {
            content = stream.readNBytes((int) before.getSize() + 1);
        }
        var after = server.lstat(path);
        if (content.length != before.getSize() || !after.isReg()
                || after.getSize() != before.getSize() || after.getMTime() != before.getMTime()) {
            throw new Rejected();
        }
        return content;
    }
}

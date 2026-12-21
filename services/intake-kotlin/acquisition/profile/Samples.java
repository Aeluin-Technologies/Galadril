package galadril.acquisition;

import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

/** Content-addressed snapshots. Gateway adds tenant, source and generation to the replay scope. */
public final class Samples {
    private Samples() {}

    /** Hash the exact bytes that will be inspected and staged. */
    public static Observation of(Job job, byte[] content) throws IOException {
        if (content.length == 0) throw new Absent();
        if (content.length > job.maxBytes()) throw new Rejected();
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(content);
            return new Observation(HexFormat.of().formatHex(digest), content);
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IOException("digest unavailable");
        }
    }
}

package galadril.acquisition;

import java.io.IOException;

/** The observation violated its read contract. */
public final class Rejected extends IOException {
    private static final long serialVersionUID = 1L;

    /** No external diagnostic can cross this boundary. */
    public Rejected() {
        super("rejected");
    }
}

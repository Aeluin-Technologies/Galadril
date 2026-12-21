package galadril.acquisition;

import java.io.IOException;

/** The upstream had no new observation in this bounded read. */
public final class Absent extends IOException {
    private static final long serialVersionUID = 1L;

    /** No external diagnostic can cross this boundary. */
    public Absent() {
        super("absent");
    }
}

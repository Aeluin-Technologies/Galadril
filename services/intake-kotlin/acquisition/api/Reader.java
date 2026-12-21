package galadril.acquisition;

import java.io.IOException;
import org.jetbrains.annotations.NotNull;

/** Approved adapter bound to the worker's local profiles and credentials. */
@FunctionalInterface
public interface Reader {
    /**
     * Read one item with bounded time and memory. Do not acknowledge an upstream item here.
     * @throws IOException if a complete valid observation cannot be produced
     */
    @NotNull Observation read(@NotNull Job job) throws IOException;
}

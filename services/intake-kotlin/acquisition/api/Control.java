package galadril.acquisition;

import java.io.IOException;
import java.util.List;
import org.jetbrains.annotations.NotNull;
import org.jetbrains.annotations.Nullable;

/** Workload-authenticated Gateway client for one isolated tenant worker. */
public interface Control {
    /** Return desired assignments. Only assignments with a lease may dispatch a read. */
    @NotNull List<@NotNull Job> poll() throws IOException;

    /**
     * Submit one result under its lease. Probe and failure outcomes carry no observation.
     * An IOException leaves the caller without a confirmed settlement.
     */
    void finish(@NotNull Job job, @NotNull String outcome, @Nullable Observation result) throws IOException;
}

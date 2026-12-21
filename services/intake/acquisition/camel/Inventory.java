package galadril.acquisition;

import java.util.TreeMap;
import org.apache.camel.CamelContext;
import org.apache.camel.model.Model;
import org.jetbrains.annotations.Nullable;

/** Offline image inspection. The host owns the disposable context and stops it after verification. */
public final class Inventory {
    private Inventory() {}

    /**
     * Resolve only build-time scheme names. Do not start new components or construct source endpoints.
     * Exercise the private templates with an inert reader, without opening a deployment profile.
     * Returns nonzero for missing prerequisites or an unexpected catalog source template.
     */
    public static int verify(@Nullable CamelContext context, boolean nativeImage) {
        if (context == null || !context.isStarted()) return 1;
        var model = context.getCamelContextExtension().getContextPlugin(Model.class);
        if (model == null) return 1;
        System.out.println("inventory engine " + (nativeImage ? "native" : "jvm"));
        System.out.println("inventory version " + context.getVersion());
        for (String scheme : CatalogNames.SCHEMES.split(" ")) {
            if (context.getComponent(scheme, true, false) != null) {
                System.out.println("inventory component " + scheme);
            }
        }
        try (var routes = new Routes(context, job -> { throw new Rejected(); })) {
            if (model.getRouteTemplateDefinition("galadril-reader") == null
                    || model.getRouteTemplateDefinition("galadril-acquire") == null) return 1;
            for (String name : CatalogNames.SOURCES.split(" ")) {
                if (model.getRouteTemplateDefinition(name) != null) return 1;
            }
        }
        var readers = new TreeMap<>(Profiles.installed(nativeImage));
        readers.forEach((id, family) -> System.out.println("inventory reader " + id + " " + family));
        System.out.println("inventory templates private-only");
        return 0;
    }
}

package galadril.acquisition;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.util.Set;

/** Read-only account, market and publication snapshots from operator-approved HTTP endpoints. */
public final class Finance {
    private static final Set<String> DRIVERS = Set.of(
            "open-banking", "powens", "press", "rss", "atom", "fix", "institutional");

    private Finance() {}

    /**
     * Read one response without following embedded links, pagination tokens or instructions.
     * Rejects mismatched profiles before network access. The caller retains lease ownership.
     */
    public static Observation read(Job job, Endpoint endpoint) throws IOException {
        if (!DRIVERS.contains(job.driver()) || !job.driver().equals(endpoint.driver())) {
            throw new Rejected();
        }
        byte[] content = Web.get(job, endpoint);
        validate(job.driver(), content);
        return Samples.of(job, content);
    }

    static void validate(String driver, byte[] content) throws IOException {
        switch (driver) {
            case "open-banking" -> {
                var root = Document.json(content);
                require(Accounts.openBanking(root));
                available(root.path("Data").path("Account").size());
            }
            case "powens" -> {
                var root = Document.json(content);
                require(Accounts.powens(root));
                available(root.path("accounts").size());
            }
            case "press" -> press(Document.json(content));
            case "rss" -> Syndication.rss(Document.xml(content));
            case "atom" -> Syndication.atom(Document.xml(content));
            case "fix" -> Syndication.market(Document.xml(content));
            case "institutional" -> Syndication.datasets(Document.xml(content));
            default -> throw new Rejected();
        }
    }

    private static void press(JsonNode feed) throws IOException {
        var items = feed.path("items");
        require("https://jsonfeed.org/version/1.1".equals(feed.path("version").textValue())
                && text(feed.path("title")) && items.isArray());
        available(items.size());
        for (var item : items) {
            require(text(item.path("id"))
                    && (text(item.path("content_text")) || text(item.path("content_html"))));
        }
    }

    private static boolean text(JsonNode value) {
        return value.isTextual() && !value.textValue().isBlank();
    }

    static void require(boolean valid) throws Rejected {
        if (!valid) throw new Rejected();
    }

    static void available(int size) throws Absent {
        if (size == 0) throw new Absent();
    }
}

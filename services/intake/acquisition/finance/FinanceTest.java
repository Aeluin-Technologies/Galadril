package galadril.acquisition;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Map;

/** Synthetic read-only upstream. No bank, trading venue or publisher is contacted. */
public final class FinanceTest {
    private static final Map<String, String> FEEDS = Map.of(
            "open-banking", """
                {"Data":{"Account":[{"AccountId":"a","Currency":"GBP"}]}}
                """,
            "powens", """
                {"accounts":[{"id":123,"id_connection":4}]}
                """,
            "fix", """
                <FIXML xmlns="http://www.fixprotocol.org/FIXML-5-0-SP2"><MktDataFull>
                <Instrmt Sym="TEST"/><Full Typ="5" Px="14.75"/></MktDataFull></FIXML>
                """,
            "rss", """
                <rss version="2.0"><channel><title>News</title><link>https://example.invalid</link>
                <description>News feed</description><item><title>Report</title></item></channel></rss>
                """,
            "atom", """
                <feed xmlns="http://www.w3.org/2005/Atom"><id>urn:demo:feed</id><title>News</title>
                <author><name>Test</name></author><updated>2025-01-01T00:00:00Z</updated>
                <entry><id>urn:demo:1</id><title>A</title><updated>2025-01-01T00:00:00Z</updated>
                <content>News</content></entry></feed>
                """,
            "press", """
                {"version":"https://jsonfeed.org/version/1.1","title":"News",
                 "items":[{"id":"release","content_text":"Report"}]}
                """,
            "institutional", """
                <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                xmlns:dcat="http://www.w3.org/ns/dcat#" xmlns:dct="http://purl.org/dc/terms/">
                <dcat:Dataset rdf:about="urn:demo:1"><dct:title>Indicators</dct:title></dcat:Dataset>
                </rdf:RDF>
                """);

    public static void main(String[] args) throws Exception {
        for (var feed : FEEDS.entrySet()) {
            for (var driver : FEEDS.keySet()) {
                if (!driver.equals(feed.getKey())) {
                    reject(driver, feed.getValue());
                }
            }
        }
        reject("fix", FEEDS.get("fix").replace("14.75", "NaN"));
        reject("fix", FEEDS.get("fix").replace("</FIXML>", "<Order/></FIXML>"));
        reject("rss", FEEDS.get("rss").replace("<item>", "<item/><item>"));
        reject("atom", FEEDS.get("atom").replace("2005/Atom", "other"));
        reject("press", FEEDS.get("press").replace("content_text", "url"));
        reject("institutional", FEEDS.get("institutional").replace("rdf:about", "about"));

        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 1);
        server.createContext("/", exchange -> {
            try (exchange) {
                if (!exchange.getRequestMethod().equals("GET")) {
                    exchange.sendResponseHeaders(405, -1);
                    return;
                }
                var key = exchange.getRequestURI().getPath().substring(1);
                byte[] response = FEEDS.get(key).getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(200, response.length);
                exchange.getResponseBody().write(response);
            }
        });
        server.start();
        try {
            for (var feed : FEEDS.entrySet()) {
                var driver = feed.getKey();
                var endpoint = new Endpoint(driver, "127.0.0.1", server.getAddress().getPort(),
                        "/" + driver, 3000, "", "");
                var job = new Job("sample", 1, "local", "feed", driver, "a".repeat(64), false, 2048, "finance");
                var first = Finance.read(job, endpoint);
                if (!Arrays.equals(first.content(), feed.getValue().getBytes(StandardCharsets.UTF_8))
                        || !first.identity().equals(Finance.read(job, endpoint).identity())) {
                    throw new AssertionError("snapshot fidelity or repeatability");
                }
            }
        } finally {
            server.stop(0);
        }
    }

    private static void reject(String driver, String content) throws IOException {
        try {
            Finance.validate(driver, content.getBytes(StandardCharsets.UTF_8));
            throw new AssertionError("invalid feed accepted for " + driver);
        } catch (Rejected expected) {
            if (expected.getCause() != null) {
                throw new AssertionError("unexpected failure detail");
            }
        }
    }
}

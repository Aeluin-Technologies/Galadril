package galadril.acquisition;

import static galadril.acquisition.Finance.available;
import static galadril.acquisition.Finance.require;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.regex.Pattern;
import org.w3c.dom.Element;

/** Namespace-aware projections. Only direct children can satisfy required fields. */
final class Syndication {
    private static final String ATOM = "http://www.w3.org/2005/Atom";
    private static final String FIX = "http://www.fixprotocol.org/FIXML-5-0-SP2";
    private static final String RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#";
    private static final String DCAT = "http://www.w3.org/ns/dcat#";
    private static final String TERMS = "http://purl.org/dc/terms/";
    private static final Pattern PRICE = Pattern.compile("-?[0-9]{1,18}([.][0-9]{1,12})?");

    static void rss(Element root) throws IOException {
        require(is(root, null, "rss") && "2.0".equals(root.getAttribute("version")));
        var channel = one(root, null, "channel");
        require(text(channel, null, "title") && text(channel, null, "link")
                && text(channel, null, "description"));
        var items = children(channel, null, "item");
        available(items.size());
        for (var item : items) {
            require(text(item, null, "title") || text(item, null, "description"));
        }
    }

    static void atom(Element root) throws IOException {
        require(is(root, ATOM, "feed"));
        metadata(root);
        var entries = children(root, ATOM, "entry");
        available(entries.size());
        for (var entry : entries) metadata(entry);
    }

    private static void metadata(Element element) throws Rejected {
        require(text(element, ATOM, "id") && text(element, ATOM, "title")
                && text(element, ATOM, "updated"));
    }

    static void datasets(Element root) throws IOException {
        require(is(root, RDF, "RDF"));
        var datasets = children(root, DCAT, "Dataset");
        available(datasets.size());
        for (var dataset : datasets) {
            require(!dataset.getAttributeNS(RDF, "about").isBlank()
                    && text(dataset, TERMS, "title"));
        }
    }

    static void market(Element root) throws Rejected {
        require(is(root, FIX, "FIXML"));
        var snapshot = one(root, FIX, "MktDataFull");
        for (var child = root.getFirstChild(); child != null; child = child.getNextSibling()) {
            require(!(child instanceof Element) || child == snapshot);
        }
        require(!one(snapshot, FIX, "Instrmt").getAttribute("Sym").isBlank());
        var prices = children(snapshot, FIX, "Full");
        require(!prices.isEmpty());
        for (var price : prices) {
            require("5".equals(price.getAttribute("Typ"))
                    && PRICE.matcher(price.getAttribute("Px")).matches());
        }
    }

    private static boolean is(Element node, String namespace, String name) {
        return Objects.equals(namespace, node.getNamespaceURI()) && name.equals(node.getLocalName());
    }

    private static Element one(Element parent, String namespace, String name) throws Rejected {
        var found = children(parent, namespace, name);
        require(found.size() == 1);
        return found.getFirst();
    }

    private static boolean text(Element parent, String namespace, String name) {
        var found = children(parent, namespace, name);
        return found.size() == 1 && !found.getFirst().getTextContent().isBlank();
    }

    private static List<Element> children(Element parent, String namespace, String name) {
        var result = new ArrayList<Element>();
        for (var child = parent.getFirstChild(); child != null; child = child.getNextSibling()) {
            if (child instanceof Element element && is(element, namespace, name)) result.add(element);
        }
        return result;
    }
}

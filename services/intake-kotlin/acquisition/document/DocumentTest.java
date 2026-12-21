package galadril.acquisition;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.w3c.dom.Element;

/** Independent malformed documents and generated depth boundaries, with no network fixtures. */
public final class DocumentTest {
    private DocumentTest() {}

    private interface Decoder {
        void parse(byte[] value) throws IOException;
    }

    private static byte[] bytes(String value) {
        return value.getBytes(StandardCharsets.UTF_8);
    }

    private static void reject(Decoder decoder, String value) {
        reject(decoder, bytes(value));
    }

    private static void reject(Decoder decoder, byte[] value) {
        try {
            decoder.parse(value);
            throw new AssertionError("untrusted document accepted");
        } catch (IOException expected) {
            if (expected.getCause() != null || !"rejected".equals(expected.getMessage())) {
                throw new AssertionError("parser diagnostics exposed");
            }
        }
    }

    private static void depthBoundaries() throws IOException {
        for (int depth = 1; depth <= 40; depth++) {
            String array = "[".repeat(depth) + "0" + "]".repeat(depth);
            String elements = "<x>".repeat(depth) + "0" + "</x>".repeat(depth);
            if (depth <= 32) {
                Document.json(bytes(array));
                Document.xml(bytes(elements));
            } else {
                reject(Document::json, array);
                reject(Document::xml, elements);
            }
        }
    }

    /** Exercise both parsing contracts, including wide trees and tiny but expensive structures. */
    public static void main(String[] args) throws IOException {
        reject(Document::json, "{\"x\":1,\"x\":2}");
        reject(Document::json, "{\"nested\":{\"x\":1,\"\\u0078\":2}}");
        reject(Document::json, "\"\\ud800\"");
        reject(Document::json, new byte[] {'"', -1, '"'});
        reject(Document::json, "[] {}");
        reject(Document::json, "");
        reject(Document::json, "1e9999");
        reject(Document::json, "9".repeat(129));
        reject(Document::json, "\"" + "x".repeat(65537) + "\"");
        reject(Document::json, "{\"" + "x".repeat(257) + "\":0}");
        reject(Document::json, "[" + "0,".repeat(65536) + "0]");
        reject(Document::xml, "<!DOCTYPE x><x/>");
        reject(Document::xml, new byte[] {'<', 'x', '>', -1, '<', '/', 'x', '>'});
        reject(Document::xml, "<" + "a".repeat(257) + "/>");
        reject(Document::xml, "<x id='" + "a".repeat(65537) + "'/>");
        StringBuilder attributes = new StringBuilder("<x");
        for (int i = 0; i < 64; i++) {
            attributes.append(" a").append(i).append("='b'");
        }
        Document.xml(bytes(attributes + "/>"));
        reject(Document::xml, attributes + " extra='b'/>");
        reject(Document::xml, "<!DOCTYPE x [<!ENTITY a SYSTEM 'urn:blocked'>]><x>&a;</x>");
        reject(Document::xml, "<x xmlns='http://www.w3.org/2001/XInclude'/>");
        reject(Document::xml, "<?xml-stylesheet href='urn:blocked'?><x/>");
        reject(Document::xml, "<x><private></x>");
        reject(Document::xml, "<x>" + "<a/>".repeat(65536) + "</x>");
        reject(Document::xml, "<x>" + "x".repeat(65537) + "</x>");
        String padding = " ".repeat(2_097_152);
        reject(Document::xml, padding + "<x/>");
        reject(Document::json, padding + "[]");
        depthBoundaries();
        Document.json(bytes("{\"" + "a".repeat(256) + "\":\"" + "x".repeat(65536) + "\"}"));
        Document.xml(bytes("<x>" + "x".repeat(65536) + "</x>"));

        Element root = Document.xml(bytes("<f:x xmlns:f='urn:feed' id='a'>é&amp;😀</f:x>"));
        if (!"urn:feed".equals(root.getNamespaceURI()) || !"a".equals(root.getAttribute("id"))
                || !"é&😀".equals(root.getTextContent())
                || !Document.json(bytes("{\"a\":[true]}")).path("a").path(0).asBoolean()) {
            throw new AssertionError("valid document lost information");
        }
    }
}

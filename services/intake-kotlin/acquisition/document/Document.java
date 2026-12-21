package galadril.acquisition;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import javax.xml.parsers.ParserConfigurationException;
import org.w3c.dom.DOMException;
import org.w3c.dom.Element;
import org.xml.sax.SAXException;

/** Bounded document decoding for untrusted feed snapshots. Callers retain the original bytes. */
public final class Document {
    private static final int MAX_BYTES = 2_097_152;
    static final int MAX_DEPTH = 32;
    static final int MAX_TOKENS = 65_536;
    static final int MAX_VALUE = 65_536;
    static final int MAX_NAME = 256;

    private static final ObjectMapper JSON = new ObjectMapper(JsonFactory.builder()
            .disable(JsonFactory.Feature.CANONICALIZE_FIELD_NAMES)
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .streamReadConstraints(StreamReadConstraints.builder()
                    .maxDocumentLength(MAX_BYTES)
                    .maxNestingDepth(MAX_DEPTH)
                    .maxTokenCount(MAX_TOKENS)
                    .maxNumberLength(128)
                    .maxStringLength(MAX_VALUE)
                    .maxNameLength(MAX_NAME)
                    .build())
            .build()).enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);

    private Document() {}

    private static String decode(byte[] content) throws IOException {
        if (content == null || content.length == 0 || content.length > MAX_BYTES) {
            throw new Rejected();
        }
        return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(content)).toString();
    }

    /** Returns one UTF-8 JSON value or throws a redacted rejection on malformed or oversized input. */
    public static JsonNode json(byte[] content) throws IOException {
        try {
            JsonNode root = JSON.readTree(decode(content));
            checkValues(root);
            return root;
        } catch (IOException invalid) {
            throw new Rejected();
        }
    }

    // Jackson checks buffer growth in chunks. Enforce exact decoded lengths as well.
    private static void checkValues(JsonNode node) throws Rejected {
        if (node == null || node.isMissingNode()
                || (node.isFloatingPointNumber() && !Double.isFinite(node.doubleValue()))) {
            throw new Rejected();
        }
        if (node.isTextual()) {
            checkText(node.textValue(), MAX_VALUE);
        } else if (node.isObject()) {
            for (var field : node.properties()) {
                checkText(field.getKey(), MAX_NAME);
                checkValues(field.getValue());
            }
        } else if (node.isArray()) {
            for (JsonNode child : node) {
                checkValues(child);
            }
        }
    }

    private static void checkText(String value, int limit) throws Rejected {
        if (value.length() > limit || value.codePoints().anyMatch(c -> c >= 0xd800 && c <= 0xdfff)) {
            throw new Rejected();
        }
    }

    /** Returns an isolated namespace-aware element tree without resolving external resources.
     * @throws IOException if XML is malformed, exceeds the budget or requires unsafe features
     */
    public static Element xml(byte[] content) throws IOException {
        try {
            return XmlTree.parse(decode(content));
        } catch (IOException | SAXException | DOMException invalid) {
            throw new Rejected();
        } catch (ParserConfigurationException unavailable) {
            throw new IOException();
        }
    }
}

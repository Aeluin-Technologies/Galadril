package galadril.acquisition;

import java.io.IOException;
import java.io.StringReader;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import javax.xml.parsers.SAXParserFactory;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.Attributes;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/** Charge SAX events before allocating DOM nodes. One handler belongs to one parse. */
final class XmlTree extends DefaultHandler {
    private final org.w3c.dom.Document tree;
    private Node parent;
    private int remaining = Document.MAX_TOKENS;
    private int textLength;

    private XmlTree() throws ParserConfigurationException {
        tree = DocumentBuilderFactory.newDefaultNSInstance().newDocumentBuilder().newDocument();
        parent = tree;
    }

    static Element parse(String source) throws ParserConfigurationException, SAXException, IOException {
        var factory = SAXParserFactory.newDefaultNSInstance();
        factory.setXIncludeAware(false);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        factory.setFeature("http://xml.org/sax/features/namespace-prefixes", true);
        factory.setFeature("http://xml.org/sax/features/xmlns-uris", true);
        var parser = factory.newSAXParser();
        parser.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        parser.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        parser.setProperty("jdk.xml.maxElementDepth", Document.MAX_DEPTH);
        parser.setProperty("jdk.xml.maxXMLNameLimit", Document.MAX_NAME);
        parser.setProperty("jdk.xml.elementAttributeLimit", 64);
        var handler = new XmlTree();
        parser.parse(new InputSource(new StringReader(source)), handler);
        return handler.tree.getDocumentElement();
    }

    private void charge(int count) throws SAXException {
        remaining -= count;
        if (remaining < 0) {
            throw new SAXException();
        }
    }

    @Override
    public void startElement(String uri, String local, String name, Attributes attributes)
            throws SAXException {
        charge(2 + attributes.getLength());
        if ("http://www.w3.org/2001/XInclude".equals(uri) || name.length() > Document.MAX_NAME) {
            throw new SAXException();
        }
        Element element = tree.createElementNS(uri, name);
        for (int i = 0; i < attributes.getLength(); i++) {
            if (attributes.getQName(i).length() > Document.MAX_NAME
                    || attributes.getValue(i).length() > Document.MAX_VALUE) {
                throw new SAXException();
            }
            element.setAttributeNS(attributes.getURI(i), attributes.getQName(i), attributes.getValue(i));
        }
        parent.appendChild(element);
        parent = element;
        textLength = 0;
    }

    @Override
    public void endElement(String uri, String local, String name) {
        parent = parent.getParentNode();
        textLength = 0;
    }

    @Override
    public void characters(char[] buffer, int start, int length) throws SAXException {
        charge(1);
        textLength += length;
        if (textLength > Document.MAX_VALUE) {
            throw new SAXException();
        }
        parent.appendChild(tree.createTextNode(new String(buffer, start, length)));
    }

    @Override
    public void processingInstruction(String target, String data) throws SAXException {
        throw new SAXException();
    }

    @Override
    public InputSource resolveEntity(String publicId, String systemId) throws SAXException {
        throw new SAXException();
    }
}

# Acquisition document readers

Feed drivers pass the original bytes to `Document.json` or `Document.xml` after
enforcing the lease's byte limit. Each call accepts at most 2 MiB of UTF-8 input,
32 open containers or elements, 65,536 tokens, 256 UTF-16 code units per name
and 65,536 per scalar string, attribute value or uninterrupted XML text run.
Malformed input raises `Rejected` without carrying parser diagnostics.
Drivers inspect the resulting tree and retain the original bytes for capture.
Neither parser validates a feed schema or grants admission.

* JSON uses the [Jackson stream constraints](https://javadoc.io/static/com.fasterxml.jackson.core/jackson-core/2.21.0/com/fasterxml/jackson/core/StreamReadConstraints.Builder.html)
  from the pinned runtime. Delimiters, field names and values consume tokens.
  Numbers are limited to 128 characters. Duplicate keys, trailing values,
  unpaired surrogate escapes and non-finite floating point values fail.
  Drivers needing exact decimal semantics must validate the original lexemes.
* XML uses the [JDK 21 JAXP controls](https://docs.oracle.com/en/java/javase/21/security/java-api-xml-processing-jaxp-security-guide.html).
  SAX reserves two tokens per element, one per attribute (at most 64 per
  element), and one per character callback before constructing a DOM.
  The result preserves namespaces, attributes and text. Comments are discarded
  and CDATA becomes text. Processing instructions, XInclude elements and DTDs
  fail. External DTDs, entities and schema retrieval are disabled.

Run `//services/intake-kotlin/acquisition/document:document_test` on BuildBuddy.
The JVM test generates paired JSON/XML inputs at depths 1 through 40 and
checks byte, width, scalar and attribute limits, namespace handling, invalid
encodings, duplicate keys and forbidden XML constructs with synthetic inputs.
It exercises no provider, endpoint, deployment, native image or live credential.

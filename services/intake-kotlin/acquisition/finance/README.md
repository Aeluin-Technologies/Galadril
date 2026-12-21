# Finance and information snapshots

`Finance.read` performs one bounded GET for an assigned job. The operator owns
the exact profile, outbound allowlist and any scoped bearer token. Only
`127.0.0.1` uses HTTP for isolated simulation. Every other endpoint uses
HTTPS through [Web](../web/Web.java). [Document](../document/Document.java)
limits JSON and XML to 2 MiB of UTF-8. A smaller job quota takes precedence.
No pagination link, XML resource, article link, HTML fragment or RDF identifier
causes another request. A valid observation contains the original whole
response and its SHA-256 digest. Whitespace or metadata changes therefore
produce a new observation. Gateway still controls admission, replay and
publication under the pinned GOL contract.

## Accepted projections

These are envelope checks on one representation per driver. They do not
establish full schema conformance, data quality, account ownership, freshness
or publication rights.

| Driver | Primary reference | Accepted snapshot |
| --- | --- | --- |
| `open-banking` | [Open Banking UK Account Information](https://github.com/OpenBankingUK/read-write-api-specs) | JSON `Data.Account` array with nonblank `AccountId` and three uppercase ASCII currency letters per row. |
| `powens` | [Powens Bank accounts](https://docs.powens.com/api-reference/products/data-aggregation/bank-accounts) | JSON `accounts` with positive signed 64-bit integer `id` and `id_connection`. |
| `fix` | [Eurex C7 FIXML public broadcasts, §5.2](https://www.eurex.com/resource/blob/3357316/327495d428525117dda9e3f99cff1356/data/Eurex%20Clearing%20FIXML%20Interface_Vol5_Rel_9_1.pdf#page=18) | FIXML 5.0 SP2 document with one `MktDataFull`, one `Instrmt` symbol and `Full` closing prices of type 5. Decimal price fields allow up to 18 integer and 12 fractional digits. |
| `rss` | [RSS 2.0](https://www.rssboard.org/rss-specification) | One unqualified channel with title, link and description. Each item needs a title or description. |
| `atom` | [RFC 4287](https://www.rfc-editor.org/rfc/rfc4287) | Atom namespace feed and entries with id, title and updated text. |
| `press` | [JSON Feed 1.1](https://www.jsonfeed.org/version/1.1/) | Named feed with item IDs and text or HTML content. Consumers must treat content as untrusted data. |
| `institutional` | [W3C DCAT 3](https://www.w3.org/TR/vocab-dcat/) | RDF/XML with direct DCAT Dataset elements, each with RDF about and one Dublin Core terms title. No vocabulary resolution. |

Empty account pages and empty publication collections yield `Absent`.
Malformed or cross-format input yields `Rejected`. The driver adds no request
headers or credentials to observations. Unknown response fields are retained,
so operators must choose dedicated data endpoints that never return secrets.
Use appropriate tenant isolation, consent, classification, redistribution
rights and retention limits for the entire snapshot.

## Evidence and limits

Run `//services/intake-kotlin/acquisition/finance:all` via the repository's
BuildBuddy-only test configuration. The JVM `accounts_test` enumerates numeric
and string IDs from −64 through 64 and checks malformed account rows.
`finance_test` uses a loopback HTTP simulator with seven synthetic fixtures,
verifies exact bytes and repeatable identities, and submits all 42 wrong
driver/fixture pairs plus malformed cases. No provider data is bundled.

No live TLS endpoint, provider credentials, OAuth consent or refresh, bank
mTLS/signing, exchange session, market entitlement or publisher license was
tested. FIX requires an authorized snapshot exporter. The driver cannot
open a FIX session, submit an order or initiate a payment. There is no article
scraping, incremental synchronization or cursor handling. Native image
support, sustained load and delivery through Gateway to Vision require
separate qualification.

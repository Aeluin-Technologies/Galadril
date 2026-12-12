# Read-only email ingestion

The Utils catalog publishes **Read incoming emails** (`utils.input.email`). The
`communication.mail` ontology package retains its historical GOL modules and
maps the input to `communication.mail::Message` when a pipeline binds it.

## Configure a source

Install and activate the exact Utils release for the tenant first. Studio
uses Gateway's authorized catalogue to discover the settings panel and the
resource selector. See the [Utils installation guide](../src/operations/utils_email.md).

1. Configure an inbound mailbox in Email settings. Credentials stay in the
   mailbox service. The pipeline only carries the non-secret connection ID.
2. In Pipelines, add **Read incoming emails** and select that account. The source
   uses the `email` input group, the JSON parser and the plugin-owned schema
   mounted as `schemas/avro/email.avsc`. Registry binds the immutable source revision and the selected mailbox. Newly
   collected objects match `email-ACCOUNT_ID-[a-f0-9]+\.json$`.
3. Publish the pipeline and enable pipeline collection in the mailbox settings.
   Internal Gateway admission verifies the mailbox and source authorization.
   If the deployment changes the presigned storage origin, configure
   `UTILS_INGESTION_STORAGE_ORIGINS` at deployment time.

Mailbox collection uses IMAP read-only selection and `BODY.PEEK`. Attachment
uploads are finalized before the canonical JSON message envelope. Its
`resource_links` version 1 records the primary object name and the exact
secondary keys and digests. Gateway verifies provenance, live permissions
and the operator's tenant/group binding before secondary resource admission.
`ingested` indicates a finalized Gateway upload.
Verify Intake delivery of the Avro record and the selected downstream output
independently when qualifying a pipeline.

Thread analysis, reply decisions, drafting, SMTP delivery, tracking, and Mail
MCP tools are deferred. Historical data and ontology revisions remain available
under their existing authorization and retention rules.

Utils maps fields used for search to versioned `metadata.evidence_v1` and
fields used for filters to `metadata.condition_fields_v1`. The plugin
declares the available condition labels in its source parameter schema.
Historical objects and pipeline revisions retain their stored fields. The
new projections apply to newly produced records unless the operator chooses
an explicit, reviewed migration.

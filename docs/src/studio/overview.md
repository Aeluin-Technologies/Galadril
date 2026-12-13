# Galadril Studio

Studio is a service designed to visualize data analyzed and retrieved by
Galadril. Unlike the pipeline, which is configured using YAML, Studio is
configured via a user interface.

Since data and user requirements vary, customization is key. Instead of
providing fixed dashboards, Galadril offers a suite of premade components,
allowing you to assemble a dashboard that fits your exact needs.

Studio discovers plugin UI from Gateway after authentication. The same image
can show different authorized routes, settings panels and actions for two
tenants. Registry activation and current user permissions determine the
catalogue. Studio renders declarative descriptions with its own components
and discards private data and mounted views when the session changes.
See the [Studio extension contract](../architecture/galadril_plugin_api.md#studio-extensions).

## Plugin catalog

Open **Plugin catalog** from the navigation rail. Use **Available plugins**
to compare publishers, versions and requested access. Switch between cards
and a table or sort by name, publisher or category. Opening the product
page reads its metadata without invoking the plugin.

1. Select the version and review its dependencies. If the plugin requires
   inputs, fill them in or save a draft. Drafts last only for this catalog
   session. Review the proposed outputs and permissions before activating.
2. Under **Installed plugins**, select a release to edit installation
   parameters, change version or deactivate it. Editing parameters keeps
   the installed version.
3. Use **Configuration** on an active plugin to manage its resources. You
   can also find authorized configuration pages in the command bar. If
   the link is missing, check activation and your access to the resource.

**Import a plugin** submits a private ZIP for operator review. Under
**Available plugins**, authorized managers can see pending submissions
for their tenant, including the version and archive digest. There are no
installation controls on a pending submission. Approval makes a release
available to that tenant. Activation always requires a separate decision.
Official releases published globally appear in every tenant's catalog.
Each tenant activates its own releases independently.
See the [package requirements](../architecture/galadril_plugin_api.md#importing-a-package-for-review)
and [marketplace contract](../architecture/galadril_plugin_api.md#plugin-marketplace).

When a deactivated release still has a retained installation, choose whether
to resume it or start fresh. Resume keeps the original data namespace. A
fresh installation detaches the old namespace from the catalog. It cannot
be recovered later through this control. A compatible version replacement
carries the existing namespace forward. Review the
[installation lifecycle](../architecture/plugin-installation.md) before
confirming a change.

## Working with plugin records

Open an activated application page. For a plugin with a business context,
Studio uses the approved GOL schema for its editor. A page ID matching a
lowercase object or relation name selects that type initially. Other pages
start with the first declared root.

1. Choose a workspace. The default personal workspace uses the installation
   UUID. Keep any custom UUID for the next visit. **Choose a project** lists
   projects available to your account. Access to individual records and
   documents still depends on their own permissions.
2. Select an object or relation and **Load records**. Use **Filter by** and
   **Exact value** to narrow the results. **Order this page by** sorts the
   current batch. Choose an ISO date field to read events in chronological
   order. **Next page** loads another batch in record ID order.
3. Choose **New record**. Enter an assigned ID or use **Reserve record ID**
   if the operator has configured [authoring access](../architecture/gol-instance-authorization.md).
   Select existing records for references and relation participants.
   String fields support multiline drafts. Enter lists as JSON arrays and
   qualified enumeration values as JSON strings with double quotes.
4. Save the record. To change it later, select **Edit**. If the record or
   definition changed while editing, reload and review the current revision
   before retrying. Changing workspace or closing the page discards drafts.
5. Open **Related records** on an entity to inspect the authorized fields,
   participants and linked documents in its bounded neighborhood.

See the [plugin application data contract](../architecture/plugin-instances.md)
for authorization requirements and schema limits.

### Documents and private values

Use **Choose from Library** to link an accessible file or **Upload to Library**
to create one. Canceling an edit leaves the uploaded file in Library. Saving
the record establishes the link.

When creating a record with no documents, an approved source plugin may
appear under **Find documents**. Use the same workspace ID in both plugins.
For personal workspaces the two installation defaults may differ. Choose
one source document, review the indicated revision and save. Gateway
checks both releases, the source revision and your current access to the
[document](../architecture/plugin-documents.md).

In a personal workspace, **Manage vault** becomes available for declared
slots once a record has an ID, even before its first save. For a connector
that accepts a credential pair, select **Store a username and password**.
Use **Private value** alone when the connector expects a single value.
Keep secrets out of ordinary record fields, prompts and attachments.
Copy only the returned reference and revision into the corresponding
record fields when the schema requires them. Canceling a record edit
leaves the vault entry in place. Check its retention period and use the
[owner controls](../architecture/plugin-vault.md) to replace or revoke it.

### Search and questions

Use **Explore associations** with an approved embedding space ID to rank
records in the current context. **Search linked documents** uses HippoRAG
and shows available passage locations and ESKG references. Results depend
on the document index, embedding profile and live permissions.

**Ask Pengolo** starts a separate temporary chat for each question. By
default Studio supplies a scope for authorized references and sends no
selected record fields. To share approved values, review each displayed
value, check the ones you want and confirm sharing with the selected model
for this question. Changing the model, question or selection clears consent.
Gateway checks the current revision, definition and permissions before
reading the selected values. The next question starts with no selection.

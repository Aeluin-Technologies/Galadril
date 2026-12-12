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

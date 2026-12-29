import type { Page, Route } from "@playwright/test";
import { expect } from "@playwright/test";
import { records } from "../shared/records.ts";
import type { graphQL } from "./graphql-fixture.ts";

export interface FixtureRelease {
  capabilityId: string;
  version: string;
  revision: string;
  frontend: Record<string, unknown>;
}

const capabilityId = "survey.input.mailbox";

const revision = "3ff07a7e-1626-41cd-a932-99e428702c60";

/** Synthetic settings, intentionally independent of the installed catalog. */
export const mailboxExtension = (): FixtureRelease => ({
  capabilityId,
  version: "2.3.4",
  revision,
  frontend: {
    version: 1,
    permission: "view",
    entries: [
      {
        id: "email",
        kind: "settings",
        title: "Email accounts",
        route: "/settings/email",
        layout: "table",
        icon: "connection",
        description: "Configure the survey team's inboxes.",
        loadAction: "settings_accounts",
        target: "email-account",
        results: [
          { id: "id", label: "Row identifier", hidden: true },
          { id: "account", label: "Connection identifier", hidden: true },
          {
            id: "account_revision",
            label: "Connection revision",
            hidden: true,
          },
          { id: "name", label: "Name" },
          { id: "address", label: "Email address" },
          { id: "sync_status", label: "Synchronization" },
          { id: "imap_host", label: "IMAP server", hidden: true },
          { id: "smtp_host", label: "SMTP server", hidden: true },
          { id: "smtp_port", label: "SMTP port", hidden: true },
          { id: "sender_name", label: "Sender name", hidden: true },
          { id: "folders", label: "Folders", hidden: true },
          { id: "poll_seconds", label: "Poll interval", hidden: true },
          { id: "enabled", label: "Automatic synchronization", hidden: true },
          { id: "ingest", label: "Pipeline collection", hidden: true },
          {
            id: "ingest_historical",
            label: "Collect older messages",
            hidden: true,
          },
          {
            id: "last_sync",
            label: "Last successful synchronization",
            hidden: true,
          },
          { id: "can_edit", label: "May edit", hidden: true },
          { id: "can_delete", label: "May delete", hidden: true },
          { id: "can_grant", label: "May manage access", hidden: true },
          { id: "can_use", label: "May test or synchronize", hidden: true },
          { id: "can_reveal", label: "May view login", hidden: true },
        ],
        children: ["email-add"],
      },
      {
        id: "email-add",
        kind: "action",
        title: "Connect an email account",
        target: "email-connect",
      },
      {
        id: "email-connect",
        kind: "modal",
        title: "Connect an email account",
        layout: "wizard",
        icon: "connection",
        action: "settings_create",
        actionLabel: "Save connection",
        description:
          "Check the mailbox configuration before saving the connection.",
        steps: [
          {
            id: "address",
            title: "Email address",
            description:
              "Look up connection settings using the mailbox address.",
            action: "settings_discover",
          },
          {
            id: "servers",
            title: "Server settings",
            description: "Review and verify the hostnames.",
            action: "settings_validate",
          },
          {
            id: "credentials",
            title: "Credentials",
            description: "Provide the mailbox login to verify access.",
          },
        ],
        results: [
          { id: "imap_host", label: "IMAP server", hidden: true },
          { id: "smtp_host", label: "SMTP server", hidden: true },
          { id: "smtp_port", label: "SMTP port", hidden: true },
        ],
        fields: [
          {
            id: "address",
            label: "Email address",
            type: "email",
            required: true,
            step: "address",
          },
          {
            id: "imap_host",
            label: "IMAP server",
            type: "host",
            required: true,
            help: "Always uses verified TLS on port 993.",
            step: "servers",
          },
          {
            id: "smtp_host",
            label: "SMTP server",
            type: "host",
            help: "Optional endpoint settings. This connection collects incoming messages.",
            step: "servers",
          },
          {
            id: "smtp_port",
            label: "SMTP port",
            type: "integer",
            min: 1,
            max: 65535,
            help: "Use an approved TLS port for this provider.",
            step: "servers",
          },
          {
            id: "name",
            label: "Connection name",
            type: "text",
            required: true,
            step: "credentials",
          },
          {
            id: "username",
            label: "Username",
            type: "text",
            required: true,
            step: "credentials",
          },
          {
            id: "password",
            label: "Password or app password",
            type: "password",
            required: true,
            step: "credentials",
          },
        ],
      },
      {
        id: "email-account",
        kind: "resource",
        title: "Email account",
        layout: "stack",
        icon: "connection",
        description:
          "Manage the selected connection and its collection settings.",
        results: [
          { id: "name", label: "Name" },
          { id: "address", label: "Email address" },
          { id: "imap_host", label: "IMAP server" },
          { id: "smtp_host", label: "SMTP server" },
          { id: "sync_status", label: "Synchronization" },
          { id: "last_sync", label: "Last successful synchronization" },
        ],
        children: [
          "email-edit-identity",
          "email-edit-servers",
          "email-change-password",
          "email-edit-collection",
          "email-test",
          "email-sync",
          "email-show-login",
          "email-manage-access",
          "email-remove",
        ],
      },
      {
        id: "email-edit-identity",
        kind: "action",
        title: "Edit account details",
        target: "email-identity",
        when: { field: "can_edit", equals: true },
      },
      {
        id: "email-identity",
        kind: "modal",
        title: "Edit account details",
        when: { field: "can_edit", equals: true },
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "account_revision",
            label: "Connection revision",
            type: "integer",
            context: true,
            required: true,
            min: 1,
          },
          {
            id: "name",
            label: "Connection name",
            type: "text",
            required: true,
          },
          { id: "sender_name", label: "Display name", type: "text" },
        ],
        action: "settings_update_identity",
        actionLabel: "Save account details",
      },
      {
        id: "email-edit-servers",
        kind: "action",
        title: "Edit server settings",
        target: "email-servers",
        when: { field: "can_edit", equals: true },
      },
      {
        id: "email-servers",
        kind: "modal",
        title: "Edit server settings",
        when: { field: "can_edit", equals: true },
        description:
          "Verify new hostnames and credentials together before changing the connection.",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "account_revision",
            label: "Connection revision",
            type: "integer",
            context: true,
            required: true,
            min: 1,
          },
          {
            id: "imap_host",
            label: "IMAP server",
            type: "host",
            required: true,
            help: "Always uses verified TLS on port 993.",
          },
          {
            id: "smtp_host",
            label: "SMTP server",
            type: "host",
            help: "Optional endpoint settings. This connection collects incoming messages.",
          },
          {
            id: "smtp_port",
            label: "SMTP port",
            type: "integer",
            min: 1,
            max: 65535,
            help: "Use an approved TLS port for this provider.",
          },
          { id: "username", label: "Username", type: "text", required: true },
          {
            id: "password",
            label: "Password or app password",
            type: "password",
            required: true,
          },
        ],
        action: "settings_update_servers",
        actionLabel: "Save server settings",
      },
      {
        id: "email-change-password",
        kind: "action",
        title: "Change password",
        target: "email-credentials",
        when: { field: "can_edit", equals: true },
      },
      {
        id: "email-credentials",
        kind: "modal",
        title: "Change password",
        when: { field: "can_edit", equals: true },
        description:
          "Verify the replacement password against the configured IMAP server.",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "account_revision",
            label: "Connection revision",
            type: "integer",
            context: true,
            required: true,
            min: 1,
          },
          {
            id: "imap_host",
            label: "IMAP server",
            type: "host",
            context: true,
            required: true,
          },
          {
            id: "password",
            label: "Password or app password",
            type: "password",
            required: true,
          },
        ],
        action: "settings_rotate",
        actionLabel: "Save password",
      },
      {
        id: "email-edit-collection",
        kind: "action",
        title: "Edit collection",
        target: "email-collection",
        when: { field: "can_edit", equals: true },
      },
      {
        id: "email-collection",
        kind: "modal",
        title: "Edit collection",
        when: { field: "can_edit", equals: true },
        action: "settings_update_collection",
        actionLabel: "Save collection settings",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "account_revision",
            label: "Connection revision",
            type: "integer",
            context: true,
            required: true,
            min: 1,
          },
          {
            id: "folders",
            label: "Folders",
            type: "text",
            required: true,
            help: "Separate folder names with commas.",
          },
          {
            id: "poll_seconds",
            label: "Poll interval (seconds)",
            type: "integer",
            required: true,
            min: 60,
            max: 86400,
          },
          {
            id: "enabled",
            label: "Synchronize automatically",
            type: "boolean",
            required: true,
          },
          {
            id: "ingest",
            label: "Send messages to pipelines",
            type: "boolean",
            required: true,
            help: "Requires an authorized ingestion identity and published email pipeline.",
          },
          {
            id: "ingest_historical",
            label: "Collect older messages",
            type: "boolean",
            required: true,
            help: "Include messages that arrived before this connection was configured.",
          },
        ],
      },
      {
        id: "email-test",
        kind: "action",
        title: "Test connection",
        when: { field: "can_use", equals: true },
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
        ],
        action: "settings_test",
        actionLabel: "Test connection",
      },
      {
        id: "email-sync",
        kind: "action",
        title: "Synchronize now",
        when: { field: "can_use", equals: true },
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
        ],
        action: "settings_sync",
        actionLabel: "Synchronize now",
        results: [{ id: "collected", label: "Messages collected" }],
      },
      {
        id: "email-show-login",
        kind: "modal",
        title: "View login",
        when: { field: "can_reveal", equals: true },
        description: "Show the connection login name.",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
        ],
        action: "settings_reveal_login",
        actionLabel: "Show login",
        results: [{ id: "username", label: "Username" }],
      },
      {
        id: "email-manage-access",
        kind: "action",
        title: "Manage connection access",
        target: "email-grants",
        when: { field: "can_grant", equals: true },
      },
      {
        id: "email-grants",
        kind: "resource",
        title: "Manage connection access",
        when: { field: "can_grant", equals: true },
        description:
          "Review permissions granted to members of this organization.",
        layout: "table",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
        ],
        loadAction: "settings_account_grants",
        target: "email-grant",
        results: [
          { id: "id", label: "Row identifier", hidden: true },
          { id: "target_user", label: "Member" },
          { id: "permissions", label: "Permissions" },
        ],
        children: ["email-grant"],
      },
      {
        id: "email-grant",
        kind: "form",
        title: "Manage a member’s permissions",
        when: { field: "can_grant", equals: true },
        description:
          "Select the rights to grant. Leaving the selection empty revokes the existing grant.",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "target_user",
            label: "Member ID",
            type: "text",
            required: true,
          },
          {
            id: "rights",
            label: "Permissions",
            type: "select",
            options: [
              { value: "view", label: "View connection settings" },
              { value: "use", label: "Test and synchronize the connection" },
              { value: "edit", label: "Edit the connection" },
              { value: "delete", label: "Delete the connection" },
              { value: "reveal", label: "View the login name" },
            ],
            multiple: true,
          },
        ],
        action: "settings_grant",
        actionLabel: "Save permissions",
      },
      {
        id: "email-remove",
        kind: "modal",
        title: "Delete connection",
        when: { field: "can_delete", equals: true },
        description:
          "Stop collection and remove the saved connection from Galadril. Messages stored at the provider remain available there.",
        fields: [
          {
            id: "account",
            label: "Connection identifier",
            type: "text",
            context: true,
            required: true,
          },
          {
            id: "account_revision",
            label: "Connection revision",
            type: "integer",
            context: true,
            required: true,
            min: 1,
          },
        ],
        action: "settings_delete",
        actionLabel: "Delete connection",
      },
    ],
    actions: [
      "consent_providers",
      "consent_begin",
      "consent_complete",
      "resource_options",
      "settings_accounts",
      "settings_discover",
      "settings_validate",
      "settings_create",
      "settings_update_identity",
      "settings_update_servers",
      "settings_update_collection",
      "settings_rotate",
      "settings_test",
      "settings_sync",
      "settings_reveal_login",
      "settings_account_grants",
      "settings_grant",
      "settings_delete",
    ],
  },
});

/** Return the admitted UI descriptors for the fixture's current session. */
export const extensionQuery = (
  route: Route,
  input: ReturnType<typeof graphQL>,
  releases: readonly FixtureRelease[],
): Promise<void> | undefined => {
  if (input.query.includes("extensionUi"))
    return route.fulfill({
      json: { data: { extensionUi: JSON.stringify(releases) } },
    });
};

/** Approved catalog rows mirror the active releases admitted by the fixture. */
export const extensionMarketplace = (
  route: Route,
  input: ReturnType<typeof graphQL>,
  releases: readonly FixtureRelease[],
): Promise<void> | undefined => {
  if (!input.query.includes("pluginMarketplace")) return;
  const active = releases.map(
    ({ capabilityId, version, revision, frontend }) => {
      const entry = records(frontend.entries).find(
        (item) => item.kind === "settings",
      );
      const name =
        typeof entry?.title === "string" ? entry.title : capabilityId;
      return {
        capabilityId,
        version,
        revision,
        state: "active",
        canManage: false,
        marketplace: {
          name: `${name} plugin`,
          description: "Approved for this test organization.",
          publisher: "Field Lab",
          origin: "community",
          configurationRequired: true,
        },
      };
    },
  );
  return route.fulfill({
    json: { data: { pluginMarketplace: JSON.stringify(active) } },
  });
};

/** Address one authorized settings entry of an exact installed release. */
export const configurationPath = (
  { capabilityId, version }: FixtureRelease,
  configure: string,
) =>
  "/marketplace?" +
  new URLSearchParams({
    view: "installations",
    plugin: capabilityId,
    version,
    configure,
  });

/** Mutations must carry the independently scoped Registry activation revision. */
export const expectExtensionOperation = (
  input: ReturnType<typeof graphQL>,
  { capabilityId, version, revision }: FixtureRelease,
) => {
  expect(input.variables).toMatchObject({ capabilityId, version, revision });
};

/** Reuse the compiled application shell for routes the Playwright fixture owns. */
export const installExtensionShell = async (page: Page, paths: RegExp) => {
  const shell = await page.request.get("/login");
  await page.route(paths, (route) =>
    route.request().isNavigationRequest()
      ? route.fulfill({ response: shell })
      : route.continue(),
  );
  await page.routeWebSocket("**/graphql", (socket) =>
    socket.onMessage(() => {}),
  );
  await page.addInitScript(() =>
    localStorage.setItem(
      "galadril_onboarding_state",
      JSON.stringify({ isTutorialCompleted: true }),
    ),
  );
};

/** Give each test an explicit subject and tenant without a real login. */
export const extensionSession = (tenant: string, subject: string) => ({
  subject,
  tenant,
  expiresAt: Math.floor(Date.now() / 1000) + 3600,
  requiresPasskey: false,
});

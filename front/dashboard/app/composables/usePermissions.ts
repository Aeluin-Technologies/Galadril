import {
  ClockIcon,
  UserGroupIcon,
  ArrowDownTrayIcon,
} from "@heroicons/vue/24/outline";
import { useDebounceFn, useEventListener } from "@vueuse/core";
import type { Ref } from "vue";
import { SpanStatusCode, trace } from "@opentelemetry/api";
import { record, records } from "#shared/records.ts";
import {
  accessGraphLayout,
  administrationError,
  generalAccessDraft,
  permissionBlocks,
  permissionImportInput,
  resourceAccessOptions,
  canSetResourceAccess,
  accessRuleIdentifier,
  roleInclusion,
  roleSyncDefaults,
} from "~/utils/administration.ts";
export type Person = {
  userId: string;
  displayName?: string | null;
  email?: string | null;
  isActive: boolean;
};
export type Role = { roleName: string; displayName?: string | null };
export type Policy = { id: string; content: string; active: boolean };
export type AccessNode = ReturnType<typeof accessGraphLayout>["nodes"][number];
export type AccessEdge = {
  id: string;
  source: string;
  target: string;
  label: string;
  data: { relations: string[] };
};
export type SyncConfiguration = {
  connectionId: string;
  claim: string;
  enabled: boolean;
  mappings: { externalGroup: string; roleName: string }[];
};
export interface DirectoryPage<T> {
  items: T[];
  after: string | null;
}
export type PermissionProps = {
  task?: "create-role";
  settings: {
    permission_import: boolean;
    connections: { domain: string; enabled: boolean; connection_id?: string }[];
  };
  users: Person[];
  roles: Role[];
  request: <T extends object>(
    query: string,
    variables?: Record<string, unknown>,
    signal?: AbortSignal,
  ) => Promise<T>;
};
export interface PermissionEvents {
  success: (message: string) => void;
  failure: (message: string) => void;
  settingsChanged: () => void;
  peopleChanged: () => void;
  managePerson: (person: Person) => void;
}

/** Owns Cedar source and drafts for one activation of the rules view. */
const usePolicyView = (request: PermissionProps["request"]) => {
  const policies = shallowRef<Policy[]>([]);
  const policyId = ref("custom-access");
  const policyContent = ref("");
  const policyActive = ref(true);
  let scope = new AbortController();

  const discard = () => {
    scope.abort();
    scope = new AbortController();
    policies.value = [];
    policyId.value = "custom-access";
    policyContent.value = "";
    policyActive.value = true;
  };
  const loadPolicies = async (signal = scope.signal) => {
    signal.throwIfAborted();
    const data = await request<{ cedarPolicies: Policy[] }>(
      "query { administration { cedarPolicies { id content active } } }",
      {},
      signal,
    );
    signal.throwIfAborted();
    policies.value = data.cedarPolicies;
  };

  return {
    policies,
    policyId,
    policyContent,
    policyActive,
    discard,
    loadPolicies,
    signal: () => scope.signal,
  };
};

const accessDenied = (failure: unknown): boolean => {
  const { code, statusCode } = record(failure);
  return (
    code === "FORBIDDEN" ||
    code === "UNAUTHENTICATED" ||
    code === "MFA_REQUIRED" ||
    statusCode === 401 ||
    statusCode === 403 ||
    statusCode === 428
  );
};

/** Supplement authorized graph nodes with optional Pengolo labels. */
const accessMapNames = async (
  signal: AbortSignal,
): Promise<Map<string, string>> => {
  const span = trace
    .getTracer("galadril.dashboard")
    .startSpan("administration.access_map.labels");
  try {
    // Permission to read these labels does not authorize or deny the map.
    const result = record(
      await $fetch<unknown>("/graphql", {
        method: "POST",
        credentials: "same-origin",
        signal,
        body: {
          query:
            "query AccessMapProjectNames { pengoloProjects { id data { name } } }",
        },
      }),
    );
    const projects = record(result.data).pengoloProjects;
    if (!Array.isArray(projects) || records(result.errors).length)
      throw new Error("Access map project names unavailable");

    const names = new Map<string, string>();
    for (const project of records(projects)) {
      const name = record(project.data).name;
      if (typeof project.id === "string" && typeof name === "string")
        names.set(`project:${project.id}`, name);
    }
    return names;
  } catch {
    if (!signal.aborted) span.setStatus({ code: SpanStatusCode.ERROR });
    return new Map<string, string>();
  } finally {
    span.end();
  }
};

const peoplePageQuery =
  "query($search: String, $after: String) { administration { users(search: $search, after: $after, limit: 20) { items { userId displayName email isActive } after } } }";
const rolePageQuery =
  "query($search: String, $after: String) { administration { roles(search: $search, after: $after, limit: 20) { items { roleName displayName } after } } }";

type RunPermissionAction = (
  action: () => Promise<void>,
  success: string,
  fallback: string,
  scope?: AbortSignal,
  onFailure?: PermissionEvents["failure"],
) => Promise<boolean>;

/** Owns directory suggestions, configuration drafts and reviewed imports for one view activation. */
const usePermissionImport = (
  props: PermissionProps,
  events: PermissionEvents,
  perform: RunPermissionAction,
  roleSearch: Readonly<Ref<string>>,
) => {
  const { t } = useI18n();
  const people = shallowRef<DirectoryPage<Person>>({ items: [], after: null });
  const roles = shallowRef<DirectoryPage<Role>>({ items: [], after: null });
  const savedConfigurations = new Map<string, SyncConfiguration>();
  const synchronization = ref<SyncConfiguration>(roleSyncDefaults());
  const syncStep = ref(1);
  const manifest = ref("");
  const reviewImport = ref(false);
  const importReviewError = ref("");
  const confirmImportSettings = ref(false);
  let reviewedManifest: ReturnType<typeof permissionImportInput> | undefined;
  let scope = new AbortController();
  let roleRequest = 0;
  const rolesTerm = ref("");
  const rolesAfter = computed(() =>
    rolesTerm.value === roleSearch.value ? roles.value.after : null,
  );

  const discard = () => {
    scope.abort();
    scope = new AbortController();
    people.value = { items: [], after: null };
    roles.value = { items: [], after: null };
    rolesTerm.value = "";
    savedConfigurations.clear();
    synchronization.value = roleSyncDefaults();
    syncStep.value = 1;
    manifest.value = "";
    reviewImport.value = false;
    importReviewError.value = "";
    confirmImportSettings.value = false;
    reviewedManifest = undefined;
  };

  const load = () => {
    const { signal } = scope;
    const initialRoleRequest = roleRequest;
    return perform(
      async () => {
        const data = await props.request<{
          roleSyncConfigurations: SyncConfiguration[];
          roles: DirectoryPage<Role>;
          users: DirectoryPage<Person>;
        }>(
          "query { administration { roleSyncConfigurations { connectionId claim enabled mappings { externalGroup roleName } } users(limit: 20) { items { userId displayName email isActive } after } roles(limit: 20) { items { roleName displayName } after } } }",
          {},
          signal,
        );
        signal.throwIfAborted();

        savedConfigurations.clear();
        for (const configuration of data.roleSyncConfigurations)
          savedConfigurations.set(configuration.connectionId, configuration);
        people.value = data.users;
        if (roleRequest === initialRoleRequest && !roleSearch.value)
          roles.value = data.roles;
      },
      "",
      t(
        "administration.copy.company_role_synchronization_could_not_be_loaded_check",
      ),
      signal,
    );
  };

  const morePeople = async () => {
    const { signal } = scope;
    const previous = people.value;
    if (!previous.after) return;

    const data = await props.request<{ users: DirectoryPage<Person> }>(
      peoplePageQuery,
      { search: null, after: previous.after },
      signal,
    );
    signal.throwIfAborted();
    people.value = {
      items: [...previous.items, ...data.users.items],
      after: data.users.after,
    };
  };

  const loadRoles = async (append: boolean) => {
    const { signal } = scope;
    const term = roleSearch.value;
    const previous = roles.value;
    if (append && !rolesAfter.value) return;
    if (!append) {
      rolesTerm.value = term;
      roles.value = { items: [], after: null };
    }

    const request = ++roleRequest;
    const data = await props.request<{ roles: DirectoryPage<Role> }>(
      rolePageQuery,
      { search: term || null, after: append ? previous.after : null },
      signal,
    );
    if (signal.aborted || request !== roleRequest || term !== roleSearch.value)
      return;
    roles.value = append
      ? {
          items: [...previous.items, ...data.roles.items],
          after: data.roles.after,
        }
      : data.roles;
  };

  const copyConfiguration = (
    configuration: SyncConfiguration,
  ): SyncConfiguration => ({
    ...configuration,
    mappings: configuration.mappings.map((mapping) => ({ ...mapping })),
  });

  const selectConnection = () => {
    const { connectionId } = synchronization.value;
    const saved = savedConfigurations.get(connectionId);
    synchronization.value = saved
      ? copyConfiguration(saved)
      : roleSyncDefaults(connectionId);
  };

  const saveSynchronization = async () => {
    const configuration = copyConfiguration(synchronization.value);
    if (!configuration.connectionId || !configuration.mappings.length) return;

    const { signal } = scope;
    await perform(
      async () => {
        await props.request(
          "mutation($configuration: RoleSyncConfigurationInput!) { administration { configureRoleSync(configuration: $configuration) } }",
          { configuration },
          signal,
        );
        signal.throwIfAborted();
        savedConfigurations.set(configuration.connectionId, configuration);
        syncStep.value = 1;
      },
      t(
        "administration.copy.company_role_synchronization_saved_mapped_access_is_reconciled",
      ),
      t("administration.copy.company_roles_could_not_be_synchronized_choose_a"),
      signal,
    );
  };

  const toggleImports = async () => {
    const { signal } = scope;
    const enabled = !props.settings.permission_import;
    await perform(
      async () => {
        await props.request(
          "mutation($enabled: Boolean!) { administration { setPermissionImport(enabled: $enabled) } }",
          { enabled },
          signal,
        );
        signal.throwIfAborted();
        events.settingsChanged();
      },
      enabled
        ? t(
            "administration.copy.permission_import_enabled_for_your_organization",
          )
        : t(
            "administration.copy.permission_import_disabled_existing_access_stays_in_place",
          ),
      t(
        "administration.copy.permission_import_settings_could_not_be_saved_check",
      ),
      signal,
    );
  };

  const reviewPermissions = () => {
    try {
      reviewedManifest = permissionImportInput({
        version: 1,
        operations: permissionBlocks(manifest.value),
      });
      importReviewError.value = "";
      reviewImport.value = true;
    } catch {
      events.failure(
        t(
          "administration.copy.complete_each_permission_change_or_correct_the_configuration",
        ),
      );
    }
  };

  const applyPermissions = async () => {
    const approved = reviewedManifest;
    if (!reviewImport.value || !approved) return;

    const { signal } = scope;
    await perform(
      async () => {
        importReviewError.value = "";
        const data = await props.request<{
          importPermissions: {
            applied: number;
            complete: boolean;
            failedAt: number | null;
          };
        }>(
          "mutation($manifest: PermissionManifestInput!) { administration { importPermissions(manifest: $manifest) { applied complete failedAt } } }",
          { manifest: approved },
          signal,
        );
        signal.throwIfAborted();

        const result = data.importPermissions;
        reviewImport.value = false;
        reviewedManifest = undefined;
        events.peopleChanged();
        if (!result.complete) {
          events.failure(
            t(
              "administration.copy.value0_changes_applied_change_value1_could_not_be",
              { value0: result.applied, value1: (result.failedAt ?? 0) + 1 },
            ),
          );
        } else
          events.success(
            t("administration.copy.value0_access_changes_applied", {
              value0: result.applied,
            }),
          );
      },
      "",
      t(
        "administration.copy.the_permission_configuration_could_not_be_imported_review",
      ),
      signal,
      (message) => {
        importReviewError.value = message;
      },
    );
  };

  return {
    people,
    roles,
    rolesAfter,
    signal: () => scope.signal,
    load,
    discard,
    morePeople,
    loadRoles,
    workflow: {
      manifest,
      reviewImport,
      importReviewError,
      confirmImportSettings,
      synchronization,
      syncStep,
      selectConnection,
      saveSynchronization,
      toggleImports,
      reviewPermissions,
      applyPermissions,
    },
  };
};

export function usePermissions(
  props: PermissionProps,
  events: PermissionEvents,
) {
  const { t, te } = useI18n();
  const { session, administrator } = useAccount();
  function formatFailure(error: unknown, fallback: string) {
    return administrationError(
      error,
      fallback,
      t("administration.service_version_mismatch"),
    );
  }

  const mode = ref<"" | "sync" | "roles" | "rules">("");
  const editorOpen = ref(false);
  let graphScope = new AbortController();
  const newRoleDetails = ref<HTMLDetailsElement>();
  const newRoleInput = ref<{ focus: () => void }>();
  watch(
    () => props.task,
    async (task) => {
      if (task !== "create-role") return;
      mode.value = "roles";
      const { signal } = graphScope;
      editorOpen.value = true;
      await nextTick();
      if (signal.aborted) return;
      if (newRoleDetails.value) newRoleDetails.value.open = true;
      newRoleInput.value?.focus();
      await choose("roles");
    },
    { immediate: true, flush: "post" },
  );
  const busy = ref(false);
  const search = ref("");
  const graph = ref<ReturnType<typeof accessGraphLayout>>({
    nodes: [],
    edges: [],
    truncated: false,
  });
  const selectedNode = ref<AccessNode>();
  const displayGraph = computed(() => ({
    ...graph.value,
    nodes: graph.value.nodes.map((node: AccessNode) => {
      const kind = t(`administration.nodeTypes.${node.data.kind}`);
      const name =
        node.label === node.data.resourceId &&
        /^[a-f0-9-]{24,64}$/i.test(node.label)
          ? node.label.slice(0, 8) + "…"
          : node.label;
      return {
        ...node,
        label: `${kind}\n${name}`,
        ariaLabel: `${kind}: ${name}`,
      };
    }),
    edges: graph.value.edges.map((edge: AccessEdge) => ({
      ...edge,
      label:
        edge.data.relations.length > 1
          ? t("administration.connection_count", {
              count: edge.data.relations.length,
            })
          : relationshipLabel(edge.data.relations[0] ?? ""),
    })),
  }));
  function relationshipLabel(relation: string) {
    const key = `administration.relations.${relation}`;
    return te(key) ? t(key) : t("administration.connected_to");
  }
  function selectAccessNode(id: string) {
    selectedNode.value = graph.value.nodes.find(
      (candidate: AccessNode) => candidate.id === id,
    );
    const node = selectedNode.value;
    if (!node) return;
    editorOpen.value = true;
    if (node.data.kind === "user" || node.data.kind === "role") {
      subject.value = `${node.data.kind}:${node.data.resourceId}`;
      selectedRole.value = "";
      parentRole.value = "";
    } else if (resourceAccessOptions(node.data.kind).length) {
      targetResource.value = node.id;
    }
  }
  function selectAccessEdge(id: string) {
    const edge = graph.value.edges.find((candidate) => candidate.id === id);
    if (!edge) return;
    selectAccessNode(edge.source);
    const target = graph.value.nodes.find(
      (node: AccessNode) => node.id === edge.target,
    );
    if (!target) return;
    if (target.data.kind === "role") {
      if (subject.value.startsWith("user:"))
        selectedRole.value = target.data.resourceId;
      else parentRole.value = target.data.resourceId;
    } else if (resourceAccessOptions(target.data.kind).length) {
      targetResource.value = target.id;
      const { signal } = graphScope;
      nextTick(() => {
        if (signal.aborted) return;
        access.value =
          edge.data.relations.find((relation: string) =>
            canSetResourceAccess(target.data.kind, relation),
          ) ??
          resourcePermissions.value[0]?.value ??
          "";
      });
    }
  }
  async function editSelectedRules() {
    editorOpen.value = false;
    ruleScope.value =
      selectedNode.value?.data.kind === "role"
        ? selectedNode.value.data.resourceId
        : "";
    await choose("rules");
  }
  function manageSelectedPerson() {
    const node = selectedNode.value;
    if (node?.data.kind !== "user") return;
    const person = people.value.find(
      (candidate) => candidate.userId === node.data.resourceId,
    );
    if (person) {
      editorOpen.value = false;
      awaitPersonEditor(person);
    }
  }
  async function renameSelected(name: string) {
    const node = selectedNode.value;
    if (!node || !["user", "role"].includes(node.data.kind)) return;
    const { signal } = graphScope;
    await perform(
      async () => {
        await props.request(
          "mutation($kind: String!, $id: String!, $name: String!) { administration { setDirectoryDisplayName(subjectType: $kind, subjectId: $id, displayName: $name) } }",
          { kind: node.data.kind, id: node.data.resourceId, name },
          signal,
        );
        await loadGraph(signal);
        signal.throwIfAborted();
        events.peopleChanged();
      },
      t("administration.display_name_saved"),
      t("administration.display_name_failed"),
    );
  }
  async function awaitPersonEditor(person: Person) {
    const { signal } = graphScope;
    await nextTick();
    if (!signal.aborted) events.managePerson(person);
  }
  const graphPeople = ref<Person[]>(props.users);
  const roleOptions = ref<Role[]>(props.roles);
  const directoryContinuation = shallowRef<{
    search: string;
    users: string | null;
    roles: string | null;
  }>();
  const activeDirectory = computed(() => {
    const continuation = directoryContinuation.value;
    if (continuation?.search === search.value) return continuation;
    return undefined;
  });
  const rolesAfter = computed(() => activeDirectory.value?.roles ?? null);
  const policyRolesAfter = ref<string | null>(null);
  let directoryEpoch = 0;
  let ruleEpoch = 0;
  const newRole = ref("");
  const subject = ref("");
  const selectedRole = ref("");
  const parentRole = ref("");
  const targetResource = ref("");
  const access = ref("");
  const ruleStep = ref(1);
  const ruleMode = ref("blocks");
  const ruleScope = ref("");
  const roleSearch = ref("");
  const policyRoles = ref<Role[]>(props.roles);
  const start = ref("08:00");
  const end = ref("18:00");
  const ruleDraft = ref<ReturnType<typeof generalAccessDraft>>();
  const ruleName = ref(t("administration.office_hours"));
  const ruleId = ref("");
  const {
    policies,
    policyId,
    policyContent,
    policyActive,
    discard: discardPolicies,
    loadPolicies,
    signal: policySignal,
  } = usePolicyView(props.request);
  const permissionImport = usePermissionImport(
    props,
    events,
    perform,
    roleSearch,
  );
  const people = computed(() =>
    mode.value === "sync"
      ? permissionImport.people.value.items
      : graphPeople.value,
  );
  const peopleAfter = computed(() =>
    mode.value === "sync"
      ? permissionImport.people.value.after
      : (activeDirectory.value?.users ?? null),
  );
  const ruleRoles = computed(() =>
    mode.value === "sync"
      ? permissionImport.roles.value.items
      : policyRoles.value,
  );
  const ruleRolesAfter = computed(() =>
    mode.value === "sync"
      ? permissionImport.rolesAfter.value
      : policyRolesAfter.value,
  );
  const choices = computed(
    () =>
      [
        {
          id: "sync",
          title: t("administration.copy.import_permissions_automatically"),
          description: t(
            "administration.copy.connect_company_groups_to_galadril_roles_new_sign",
          ),
          icon: ArrowDownTrayIcon,
        },
        {
          id: "roles",
          title: t("administration.copy.manage_roles_and_people"),
          description: t(
            "administration.copy.create_roles_give_people_access_and_explore_how",
          ),
          icon: UserGroupIcon,
        },
        {
          id: "rules",
          title: t("administration.copy.set_general_access_rules"),
          description: t(
            "administration.copy.choose_when_people_can_use_their_access_with",
          ),
          icon: ClockIcon,
        },
      ] as const,
  );
  const resources = computed<AccessNode[]>(() =>
    graph.value.nodes.filter(
      (node: AccessNode) => resourceAccessOptions(node.data.kind).length,
    ),
  );
  const selectedResource = computed(() =>
    resources.value.find(
      (node: AccessNode) => node.id === targetResource.value,
    ),
  );
  const resourcePermissions = computed<{ label: string; value: string }[]>(() =>
    resourceAccessOptions(selectedResource.value?.data.kind).map(
      (option: { label: string; value: string }) => ({
        ...option,
        label: t(`administration.permissions.${option.value}`),
      }),
    ),
  );
  const resourceAccessReady = computed(() =>
    canSetResourceAccess(selectedResource.value?.data.kind, access.value),
  );
  watch(selectedResource, () => {
    access.value = resourcePermissions.value[0]?.value ?? "";
  });
  const resourceLabels = computed<Record<string, string>>(() => ({
    user: t("administration.copy.person"),
    role: t("storage.permissions.role"),
    group: t("administration.copy.data_space"),
    project: t("administration.copy.project"),
    table: t("administration.copy.table"),
    raw: t("administration.copy.source_data"),
    document: t("administration.copy.document"),
    ontology: t("administration.copy.data_model"),
    pipeline: t("administration.copy.data_pipeline"),
    conversation: t("administration.copy.conversation"),
    entity_state: t("administration.copy.data_record"),
    event: t("command_palette.item_types.event"),
  }));
  const resourceLabel = (kind: string) =>
    resourceLabels.value[kind] || t("administration.resource");
  const scopedRoles = computed(() =>
    ruleScope.value &&
    !ruleRoles.value.some((role) => role.roleName === ruleScope.value)
      ? [{ roleName: ruleScope.value }, ...ruleRoles.value]
      : ruleRoles.value,
  );
  const relatedEdges = computed(() =>
    displayGraph.value.edges.filter(
      (edge: { source: string; target: string }) =>
        edge.source === selectedNode.value?.id ||
        edge.target === selectedNode.value?.id,
    ),
  );
  const displayName = (person: Person) =>
    person.displayName || person.email || person.userId;
  function nodeLabel(id: string) {
    return (
      graph.value.nodes.find((node: AccessNode) => node.id === id)?.label ||
      t("administration.unavailable_resource")
    );
  }

  const discardRuleView = () => {
    discardPolicies();
    ruleEpoch++;
    policyRoles.value = [];
    policyRolesAfter.value = null;
    ruleScope.value = "";
    ruleStep.value = 1;
    ruleMode.value = "blocks";
    ruleDraft.value = undefined;
    ruleName.value = t("administration.office_hours");
    ruleId.value = "";
    start.value = "08:00";
    end.value = "18:00";
  };
  const discardGraph = () => {
    graphScope.abort();
    graphScope = new AbortController();
    directoryEpoch++;
    graph.value = { nodes: [], edges: [], truncated: false };
    directoryContinuation.value = undefined;
    graphPeople.value = [];
    roleOptions.value = [];
    selectedNode.value = undefined;
    editorOpen.value = false;
    subject.value = "";
    newRole.value = "";
    selectedRole.value = "";
    parentRole.value = "";
    targetResource.value = "";
    access.value = "";
  };
  watch(
    mode,
    (_view, previous) => {
      if (previous === "sync") {
        permissionImport.discard();
        roleSearch.value = "";
      } else if (previous === "rules") {
        discardRuleView();
        roleSearch.value = "";
      } else if (previous === "roles") {
        discardGraph();
        search.value = "";
      }
    },
    { flush: "sync" },
  );

  const revokePermissionView = () => {
    mode.value = "";
  };
  watch(
    [() => session.value?.tenant, () => session.value?.subject, administrator],
    revokePermissionView,
    { flush: "sync" },
  );
  useEventListener("pengolo-access-invalidated", revokePermissionView);
  onDeactivated(revokePermissionView);
  onBeforeUnmount(revokePermissionView);

  const currentViewSignal = () => {
    switch (mode.value) {
      case "sync":
        return permissionImport.signal();
      case "rules":
        return policySignal();
      case "roles":
        return graphScope.signal;
    }
  };

  const reportPermissionFailure = (
    error: unknown,
    fallback: string,
    onFailure = events.failure,
  ) => {
    const message = formatFailure(error, fallback);
    if (!accessDenied(error)) {
      onFailure(message);
      return;
    }

    // Revoking an import also unmounts the visual editor and its local draft.
    if (mode.value === "sync") revokePermissionView();
    if (mode.value === "rules") discardRuleView();
    if (mode.value === "roles") discardGraph();
    events.failure(message);
  };

  async function perform(
    action: () => Promise<void>,
    success: string,
    fallback: string,
    scope?: AbortSignal,
    onFailure?: PermissionEvents["failure"],
  ) {
    if (busy.value) return false;
    const signal = scope ?? currentViewSignal();
    busy.value = true;
    try {
      await action();
      signal?.throwIfAborted();
      if (success) events.success(success);
      return true;
    } catch (error) {
      if (signal?.aborted) return false;
      reportPermissionFailure(error, fallback, onFailure);
      return false;
    } finally {
      busy.value = false;
    }
  }
  async function loadGraph(signal = graphScope.signal) {
    signal.throwIfAborted();
    const epoch = ++directoryEpoch;
    const term = search.value;
    directoryContinuation.value = undefined;
    const current = () =>
      epoch === directoryEpoch &&
      mode.value === "roles" &&
      term === search.value;

    const result = await Promise.all([
      props.request<{
        accessGraph: { nodes: unknown[]; edges: unknown[]; truncated: boolean };
        users: DirectoryPage<Person>;
        roles: DirectoryPage<Role>;
      }>(
        "query($search: String) { administration { accessGraph(search: $search, limit: 100) { nodes { id label kind resourceId } edges { source target relation } truncated } users(search: $search, limit: 20) { items { userId displayName email isActive } after } roles(search: $search, limit: 20) { items { roleName displayName } after } } }",
        { search: term || null },
        signal,
      ),
      accessMapNames(signal),
    ]).catch((error: unknown) => {
      if (current()) throw error;
      return undefined;
    });
    signal.throwIfAborted();
    if (!result || !current()) return;

    const [data, names] = result;
    graph.value = accessGraphLayout(data.accessGraph, names);
    selectedNode.value = graph.value.nodes.find(
      (node: AccessNode) => node.id === selectedNode.value?.id,
    );
    graphPeople.value = data.users.items;
    roleOptions.value = data.roles.items;
    directoryContinuation.value = {
      search: term,
      users: data.users.after,
      roles: data.roles.after,
    };
  }
  async function moreDirectory(kind: "users" | "roles") {
    if (mode.value === "sync") {
      if (kind === "users") await permissionImport.morePeople();
      return;
    }
    const continuation = activeDirectory.value;
    const after = continuation?.[kind];
    if (!continuation || !after) return;

    const { signal } = graphScope;
    const document = kind === "users" ? peoplePageQuery : rolePageQuery;
    const data = await props
      .request<{
        users?: DirectoryPage<Person>;
        roles?: DirectoryPage<Role>;
      }>(document, { search: continuation.search || null, after }, signal)
      .catch((error: unknown) => {
        if (continuation === activeDirectory.value) throw error;
        return undefined;
      });
    if (!data || continuation !== activeDirectory.value) return;

    if (kind === "users" && data.users) {
      graphPeople.value.push(...data.users.items);
      directoryContinuation.value = {
        ...continuation,
        users: data.users.after,
      };
    } else if (kind === "roles" && data.roles) {
      roleOptions.value.push(...data.roles.items);
      directoryContinuation.value = {
        ...continuation,
        roles: data.roles.after,
      };
    }
  }
  async function loadRuleRoles(append = false) {
    if (mode.value === "sync") return permissionImport.loadRoles(append);
    if (mode.value !== "rules") return;

    const signal = policySignal();
    const epoch = ++ruleEpoch;
    const term = roleSearch.value;
    const after = append ? policyRolesAfter.value : null;
    if (!append) {
      policyRoles.value = [];
      policyRolesAfter.value = null;
    }
    const data = await props.request<{ roles: DirectoryPage<Role> }>(
      rolePageQuery,
      { search: term || null, after },
      signal,
    );
    if (epoch !== ruleEpoch || term !== roleSearch.value || signal.aborted)
      return;
    policyRoles.value = append
      ? [...policyRoles.value, ...data.roles.items]
      : data.roles.items;
    policyRolesAfter.value = data.roles.after;
  }
  async function choose(next: typeof mode.value) {
    mode.value = next;
    if (next === "roles")
      await perform(
        loadGraph,
        "",
        t("administration.copy.the_access_map_could_not_be_loaded_use"),
      );
    if (next === "rules") {
      const signal = policySignal();
      await perform(
        async () => {
          await loadPolicies(signal);
          signal.throwIfAborted();
          await loadRuleRoles();
        },
        "",
        t("administration.copy.your_saved_access_rules_could_not_be_loaded"),
        signal,
      );
    }
    if (next === "sync") await permissionImport.load();
  }
  const searchGraph = useDebounceFn((term: string, signal: AbortSignal) => {
    const current = () =>
      !signal.aborted && mode.value === "roles" && term === search.value;
    if (!current()) return;

    return loadGraph(signal).catch((error) => {
      if (!current()) return;
      reportPermissionFailure(
        error,
        t("administration.copy.your_search_could_not_be_completed_use_reload"),
      );
    });
  }, 250);
  watch(
    search,
    (term) => {
      if (mode.value === "roles") void searchGraph(term, graphScope.signal);
    },
    { flush: "sync" },
  );
  const searchRoles = useDebounceFn(
    (view: "rules" | "sync", term: string, signal: AbortSignal) => {
      const current = () =>
        !signal.aborted && mode.value === view && roleSearch.value === term;
      if (!current()) return;
      return loadRuleRoles().catch((error: unknown) => {
        if (!current()) return;
        reportPermissionFailure(
          error,
          t("administration.copy.roles_could_not_be_searched_clear_the_search"),
        );
      });
    },
    250,
  );
  watch(
    roleSearch,
    (term) => {
      const view = mode.value;
      if (view === "rules") void searchRoles(view, term, policySignal());
      if (view === "sync")
        void searchRoles(view, term, permissionImport.signal());
    },
    { flush: "sync" },
  );
  async function createRole() {
    const { signal } = graphScope;
    await perform(
      async () => {
        await props.request(
          "mutation($name: String!) { administration { createRole(roleName: $name) } }",
          { name: newRole.value.trim() },
          signal,
        );
        signal.throwIfAborted();
        newRole.value = "";
        await loadGraph(signal);
        signal.throwIfAborted();
        events.peopleChanged();
      },
      t("administration.copy.role_created_choose_who_should_receive_it_below"),
      t("administration.copy.this_role_could_not_be_created_use_a"),
    );
  }
  async function assignRole(enabled = true) {
    const { signal } = graphScope;
    await perform(
      async () => {
        await props.request(
          enabled
            ? "mutation($user: String!, $role: String!) { administration { assignRoleToUser(userId: $user, roleName: $role) } }"
            : "mutation($user: String!, $role: String!) { administration { unassignRoleFromUser(userId: $user, roleName: $role) } }",
          { user: subject.value.slice(5), role: selectedRole.value },
          signal,
        );
        await loadGraph(signal);
        signal.throwIfAborted();
        events.peopleChanged();
      },
      enabled
        ? t("administration.copy.role_assigned_the_access_map_is_up_to")
        : t("administration.copy.role_removed_the_access_map_is_up_to"),
      t("administration.copy.this_role_membership_could_not_be_changed_check"),
    );
  }
  async function includeRole(enabled = true) {
    const { signal } = graphScope;
    await perform(
      async () => {
        await props.request(
          "mutation($role: String!, $parent: String!, $enabled: Boolean!) { administration { setRoleParent(roleName: $role, parentRoleName: $parent, enabled: $enabled) } }",
          roleInclusion(selectedRole.value, parentRole.value, enabled),
          signal,
        );
        await loadGraph(signal);
      },
      t("administration.copy.role_inheritance_updated"),
      t("administration.copy.this_role_connection_could_not_be_saved_choose"),
    );
  }
  async function saveResourceAccess(enabled = true) {
    const node = resources.value.find(
      (item: AccessNode) => item.id === targetResource.value,
    );
    const separator = subject.value.indexOf(":");
    if (
      !node ||
      separator < 0 ||
      !canSetResourceAccess(node.data.kind, access.value)
    )
      return;
    const { signal } = graphScope;
    await perform(
      async () => {
        await props.request(
          "mutation($type: String!, $resource: String!, $subjectType: String!, $subject: String!, $relation: String!, $enabled: Boolean!) { administration { setResourceAccess(resourceType: $type, resourceId: $resource, subjectType: $subjectType, subjectId: $subject, relation: $relation, enabled: $enabled) } }",
          {
            type: node.data.kind,
            resource: node.data.resourceId,
            subjectType: subject.value.slice(0, separator),
            subject: subject.value.slice(separator + 1),
            relation: access.value,
            enabled,
          },
          signal,
        );
        await loadGraph(signal);
      },
      enabled
        ? t("administration.copy.data_access_granted_the_access_map_is_up")
        : t("administration.copy.data_access_removed_the_access_map_is_up"),
      t("administration.copy.this_access_change_could_not_be_saved_select"),
    );
  }
  function reviewRule() {
    try {
      ruleId.value = accessRuleIdentifier(ruleName.value);
      ruleDraft.value = generalAccessDraft({
        roles: ruleScope.value ? [ruleScope.value] : [],
        start: start.value,
        end: end.value,
      });
      ruleStep.value = 3;
    } catch (error) {
      events.failure(
        error instanceof Error
          ? error.message
          : t("administration.copy.review_the_access_hours_before_continuing"),
      );
    }
  }
  async function saveRule() {
    if (!ruleDraft.value) return;
    const signal = policySignal();
    await perform(
      async () => {
        await props.request(
          "mutation($id: String!, $configuration: GeneralAccessInput!, $active: Boolean!) { administration { configureGeneralAccess(id: $id, configuration: $configuration, active: $active) } }",
          {
            id: ruleId.value,
            configuration: ruleDraft.value,
            active: true,
          },
          signal,
        );
        await loadPolicies(signal);
        signal.throwIfAborted();
        ruleStep.value = 1;
      },
      t(
        "administration.copy.general_access_rule_saved_administrators_keep_access_to",
      ),
      t("administration.copy.this_access_rule_could_not_be_saved_check"),
      signal,
    );
  }
  async function savePolicy(
    policy: Policy = {
      id: policyId.value,
      content: policyContent.value,
      active: policyActive.value,
    },
  ) {
    const signal = policySignal();
    await perform(
      async () => {
        await props.request(
          "mutation($id: String!, $content: String!, $active: Boolean!) { administration { setCedarPolicy(policyId: $id, content: $content, isActive: $active) } }",
          policy,
          signal,
        );
        await loadPolicies(signal);
      },
      t(
        "administration.copy.access_policy_saved_administrators_keep_access_to_manage",
      ),
      t("administration.copy.this_cedar_policy_could_not_be_saved_check"),
      signal,
    );
  }
  function editPolicy(policy: Policy) {
    policyId.value = policy.id;
    policyContent.value = policy.content;
    policyActive.value = policy.active;
    ruleMode.value = "code";
  }
  return {
    mode,
    editorOpen,
    newRoleDetails,
    newRoleInput,
    busy,
    search,
    graph: displayGraph,
    relationshipLabel,
    selectedNode,
    selectAccessNode,
    selectAccessEdge,
    editSelectedRules,
    manageSelectedPerson,
    renameSelected,
    people,
    roleOptions,
    peopleAfter,
    rolesAfter,
    ruleRolesAfter,
    newRole,
    subject,
    selectedRole,
    parentRole,
    targetResource,
    access,
    ruleStep,
    ruleMode,
    ruleScope,
    roleSearch,
    ruleRoles,
    start,
    end,
    ruleDraft,
    ruleName,
    ruleId,
    policies,
    policyId,
    policyContent,
    policyActive,
    ...permissionImport.workflow,
    choices,
    resources,
    selectedResource,
    resourcePermissions,
    resourceAccessReady,
    resourceLabels,
    resourceLabel,
    scopedRoles,
    relatedEdges,
    displayName,
    nodeLabel,
    perform,
    loadGraph,
    moreDirectory,
    loadRuleRoles,
    loadPolicies,
    choose,
    createRole,
    assignRole,
    includeRole,
    saveResourceAccess,
    reviewRule,
    saveRule,
    savePolicy,
    editPolicy,
    settings: computed(() => props.settings),
    users: computed(() => props.users),
    roles: computed(() => props.roles),
    task: computed(() => props.task),
  };
}

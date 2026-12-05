import { useEventListener } from "@vueuse/core";
import { record, records } from "#shared/records.ts";
import {
  administrationResult,
  administrationError,
  normalizeCompanyDomain,
  normalizeProviderAddress,
  normalizeDiscoveryAddress,
  providerFormValues,
} from "~/utils/administration.ts";

const directoryAccessDenied = (error: unknown): boolean => {
  const failure = record(error);
  const status = failure.statusCode ?? record(failure.response).status;
  if (status === 401 || status === 403) return true;

  const details = records(record(failure.data).errors)[0];
  const code = failure.code ?? record(details?.extensions).code;
  return code === "UNAUTHENTICATED" || code === "FORBIDDEN";
};

interface Member {
  userId: string;
  displayName?: string | null;
  email?: string | null;
  isActive: boolean;
}
interface DirectoryPage<T> {
  items: T[];
  after: string | null;
}

const graphql = async <T extends object>(
  query: string,
  variables: Record<string, unknown> = {},
  signal?: AbortSignal,
): Promise<T> => {
  const response = await $fetch<{
    data?: { administration?: T };
    errors?: unknown[];
  }>("/graphql", {
    method: "POST",
    credentials: "same-origin",
    signal,
    body: { query, variables },
  });
  administrationResult(response);
  const result = response.data?.administration;
  if (!result) throw new Error("Missing administration response");
  return result;
};

interface PeopleDirectoryDependencies {
  reportSearchError: (error: unknown) => void;
  onAccessDenied: () => void;
}

/** Owns the people page, its cursor and pending reads for one administration view. */
const usePeopleDirectory = ({
  reportSearchError,
  onAccessDenied,
}: PeopleDirectoryDependencies) => {
  const userSearch = ref("");
  const page = ref<DirectoryPage<Member> & { search: string }>();
  const request = shallowRef<AbortController>();
  const searchTimer = shallowRef<ReturnType<typeof setTimeout>>();
  const users = computed(() => page.value?.items ?? []);
  const peopleLoaded = computed(() => page.value !== undefined);
  const peopleAfter = computed(() => {
    const currentPage = page.value;
    return currentPage?.search === userSearch.value ? currentPage.after : null;
  });
  const peopleRefreshing = computed(
    () => request.value !== undefined || searchTimer.value !== undefined,
  );

  const cancel = () => {
    clearTimeout(searchTimer.value);
    searchTimer.value = undefined;
    const pending = request.value;
    request.value = undefined;
    pending?.abort();
  };
  const discard = () => {
    userSearch.value = "";
    cancel();
    page.value = undefined;
  };

  /** Loads one page and keeps the current cursor on a retryable failure. */
  const refreshPeople = async (append = false): Promise<void> => {
    const after = append ? peopleAfter.value : null;
    if (append && (peopleRefreshing.value || !after)) return;

    cancel();
    const pending = new AbortController();
    request.value = pending;
    const search = userSearch.value;

    try {
      const { users: result } = await graphql<{ users: DirectoryPage<Member> }>(
        "query($search: String, $after: String) { administration { users(search: $search, after: $after, limit: 20) { items { userId displayName email isActive } after } } }",
        { search: search || null, after },
        pending.signal,
      );
      if (request.value !== pending) return;

      const items = append ? [...users.value, ...result.items] : result.items;
      page.value = { search, items, after: result.after };
    } catch (error) {
      if (request.value !== pending) return;

      if (directoryAccessDenied(error)) {
        discard();
        onAccessDenied();
      } else if (page.value?.search !== search) {
        page.value = undefined;
      }
      throw error;
    } finally {
      if (request.value === pending) request.value = undefined;
    }
  };

  const schedule = () => {
    cancel();
    searchTimer.value = setTimeout(() => {
      searchTimer.value = undefined;
      void refreshPeople().catch(reportSearchError);
    }, 250);
  };
  watch(userSearch, schedule, { flush: "sync" });

  return {
    userSearch,
    users,
    peopleLoaded,
    peopleAfter,
    peopleRefreshing,
    refreshPeople,
    cancel,
    discard,
    resume: () => {
      if (page.value?.search !== userSearch.value) schedule();
    },
  };
};

export function useAdministration() {
  const { t } = useI18n();
  function formatFailure(error: unknown, fallback: string) {
    return administrationError(
      error,
      fallback,
      t("administration.service_version_mismatch"),
    );
  }

  interface Connection {
    connection_id?: string;
    domain: string;
    protocol: string;
    enabled: boolean;
    jit_provision: boolean;
  }
  interface Settings {
    organization_name: string;
    passkey_mfa: boolean;
    permission_import: boolean;
    connections: Connection[];
  }
  interface Challenge {
    record: string;
    value: string;
  }
  const settings = ref<Settings>();
  const challenge = ref<Challenge>();
  const busy = ref(false);
  const message = ref("");
  const failed = ref(false);
  const domain = ref("");
  const protocol = ref("oidc");
  const issuer = ref("");
  const domainError = ref("");
  const issuerError = ref("");
  const detectionAddress = ref("");
  const prefilled = ref(false);
  interface ProviderPreview {
    domain: string;
    domain_verified: boolean;
    configuration: {
      protocol: "oidc" | "saml";
      issuer?: string;
      entity_id?: string;
      sign_in_url: string;
      jwks_uri?: string;
      automatic_registration?: boolean;
      signing_certificates?: number;
      saml_metadata?: string;
    };
  }
  const detectedProvider = ref<ProviderPreview>();
  async function detectProvider() {
    if (!normalizeDomainInput()) return;
    await run(
      async () => {
        const address = normalizeDiscoveryAddress(detectionAddress.value);
        detectionAddress.value = address;
        const requestedDomain = domain.value;
        detectedProvider.value = undefined;
        const data = await graphql<{ detectSsoProvider: ProviderPreview }>(
          "mutation($domain: String!, $address: String!) { administration { detectSsoProvider(domain: $domain, address: $address) { domain domain_verified: domainVerified configuration { ... on OidcProvider { protocol issuer sign_in_url: signInUrl jwks_uri: jwksUri automatic_registration: automaticRegistration } ... on SamlProvider { protocol entity_id: entityId sign_in_url: signInUrl signing_certificates: signingCertificates saml_metadata: samlMetadata } } } } }",
          { domain: requestedDomain, address },
        );
        if (
          domain.value !== requestedDomain ||
          detectionAddress.value !== address
        )
          throw new Error("Provider address changed");
        const preview = data.detectSsoProvider;
        if (preview.domain !== requestedDomain)
          throw new Error("Domain changed");
        providerFormValues(preview.configuration);
        detectedProvider.value = preview;
      },
      "",
      t("administration.copy.we_couldn_t_verify_a_provider_at_this"),
    );
  }
  function useDetectedProvider() {
    const preview = detectedProvider.value;
    if (!preview || preview.domain !== domain.value) return;
    const values = providerFormValues(preview.configuration);
    if (protocol.value !== values.protocol || issuer.value !== values.issuer) {
      clientId.value = "";
      secret.value = "";
      registrationToken.value = "";
    }
    protocol.value = values.protocol;
    issuer.value = values.issuer;
    metadata.value = values.metadata;
    prefilled.value = true;
    detectedProvider.value = undefined;
    message.value = t(
      "administration.copy.detected_settings_filled_in_review_them_below_before",
    );
  }
  function normalizeDomainInput() {
    try {
      domain.value = normalizeCompanyDomain(domain.value);
      domainError.value = "";
      return true;
    } catch {
      domainError.value = t(
        "administration.copy.enter_a_company_domain_or_work_email_such",
      );
      return false;
    }
  }
  function normalizeIssuerInput() {
    try {
      issuer.value = normalizeProviderAddress(issuer.value);
      issuerError.value = "";
      return true;
    } catch {
      issuerError.value = t(
        "administration.copy.enter_your_provider_s_https_address_without_a",
      );
      return false;
    }
  }
  const providerAddressValid = computed(() => {
    try {
      normalizeProviderAddress(issuer.value);
      return true;
    } catch {
      return false;
    }
  });
  function reviewConnection() {
    if (protocol.value === "oidc" && !normalizeIssuerInput()) return;
    providerStep.value = 3;
  }
  const clientId = ref("");
  const secret = ref("");
  const registrationToken = ref("");
  const metadata = ref("");
  const jit = ref(false);
  const linkDomain = ref("");
  const externalSubject = ref("");
  const userId = ref("");
  const organizationName = ref("");
  const providerStep = ref(1);
  const roles = ref<{ roleName: string; displayName?: string | null }[]>([]);
  const assignedRoles = ref<string[]>([]);
  const rolesAfter = ref<string | null>(null);
  const roleSearch = ref("");
  const rolesRefreshing = ref(false);
  const rolesError = ref("");
  let roleRequest: AbortController | undefined;
  let roleSearchTimer: ReturnType<typeof setTimeout> | undefined;
  const selectedUser = ref<Member>();
  const { session: account } = useAccount();
  const pending = ref<{
    title: string;
    description: string;
    action: () => Promise<void>;
    success: string;
  }>();
  function confirm(
    title: string,
    description: string,
    action: () => Promise<void>,
    success: string,
  ) {
    failed.value = false;
    message.value = "";
    pending.value = { title, description, action, success };
  }
  async function applyConfirmed() {
    const change = pending.value;
    if (!change) return;
    if (await run(change.action, change.success)) pending.value = undefined;
  }
  const cancelRoleRequest = () => {
    roleRequest?.abort();
    roleRequest = undefined;
    rolesRefreshing.value = false;
  };
  const cancelRoleSearch = () => {
    clearTimeout(roleSearchTimer);
    roleSearchTimer = undefined;
  };
  const clearRoleResults = () => {
    roles.value = [];
    assignedRoles.value = [];
    rolesAfter.value = null;
  };

  /** Loads role choices for the open member. Superseded reads cannot publish. */
  const refreshUserRoles = async (append = false): Promise<void> => {
    const subject = selectedUser.value?.userId;
    const after = append ? rolesAfter.value : null;
    if (!subject || (append && (rolesRefreshing.value || !after))) return;

    cancelRoleSearch();
    cancelRoleRequest();
    const request = new AbortController();
    roleRequest = request;
    const search = roleSearch.value;
    rolesRefreshing.value = true;
    rolesError.value = "";
    if (!append) clearRoleResults();

    try {
      const data = await graphql<{
        roles: DirectoryPage<{
          roleName: string;
          displayName?: string | null;
        }> & {
          assignedRoles: string[];
        };
      }>(
        "query($search: String, $after: String, $subject: String!) { administration { roles(search: $search, after: $after, limit: 20) { items { roleName displayName } after assignedRoles(userId: $subject) } } }",
        { search: search || null, after, subject },
        request.signal,
      );
      if (roleRequest !== request) return;

      roles.value = append
        ? [...roles.value, ...data.roles.items]
        : data.roles.items;
      assignedRoles.value = append
        ? [...assignedRoles.value, ...data.roles.assignedRoles]
        : data.roles.assignedRoles;
      rolesAfter.value = data.roles.after;
    } catch (error) {
      if (roleRequest !== request) return;

      clearRoleResults();
      rolesError.value = formatFailure(
        error,
        t("administration.copy.roles_could_not_be_loaded_retry_your_search"),
      );
    } finally {
      if (roleRequest === request) {
        roleRequest = undefined;
        rolesRefreshing.value = false;
      }
    }
  };
  watch(
    roleSearch,
    () => {
      if (!selectedUser.value) return;

      cancelRoleSearch();
      cancelRoleRequest();
      clearRoleResults();
      rolesError.value = "";
      rolesRefreshing.value = true;
      roleSearchTimer = setTimeout(() => {
        roleSearchTimer = undefined;
        void refreshUserRoles();
      }, 250);
    },
    { flush: "sync" },
  );

  /** Closes the member panel and discards role reads, cursors and errors. */
  const closeUser = () => {
    selectedUser.value = undefined;
    cancelRoleSearch();
    cancelRoleRequest();
    clearRoleResults();
    rolesError.value = "";
    roleSearch.value = "";
  };
  const openUser = (user: Member) => {
    closeUser();
    failed.value = false;
    message.value = "";
    selectedUser.value = user;
    void refreshUserRoles();
  };
  const closeMemberActions = () => {
    closeUser();
    pending.value = undefined;
  };
  const directory = usePeopleDirectory({
    reportSearchError: (error) => {
      failed.value = true;
      message.value = formatFailure(
        error,
        t("administration.copy.your_team_could_not_be_loaded_use_reload"),
      );
    },
    onAccessDenied: closeMemberActions,
  });
  const {
    userSearch,
    users,
    peopleLoaded,
    peopleAfter,
    peopleRefreshing,
    refreshPeople,
  } = directory;
  watch(
    users,
    (items) => {
      const selected = selectedUser.value;
      if (!selected) return;

      const updated = items.find((user) => user.userId === selected.userId);
      if (updated) selectedUser.value = updated;
    },
    { flush: "sync" },
  );

  const discardDirectory = () => {
    directory.discard();
    closeMemberActions();
  };
  watch(
    [() => account.value?.tenant, () => account.value?.subject],
    discardDirectory,
    { flush: "sync" },
  );
  useEventListener("pengolo-access-invalidated", discardDirectory);
  const stopDirectoryActivity = () => {
    closeUser();
    directory.cancel();
  };
  onDeactivated(stopDirectoryActivity);
  onBeforeUnmount(stopDirectoryActivity);
  onActivated(() => {
    if (settings.value) directory.resume();
  });
  function label(user: Member) {
    return user.displayName || user.email || user.userId;
  }
  function hasRole(user: string, role: string) {
    return (
      selectedUser.value?.userId === user && assignedRoles.value.includes(role)
    );
  }
  async function renamePerson(name: string) {
    const person = selectedUser.value;
    if (!person) return;
    await run(async () => {
      await graphql(
        'mutation($id: String!, $name: String!) { administration { setDirectoryDisplayName(subjectType: "user", subjectId: $id, displayName: $name) } }',
        { id: person.userId, name },
      );
      if (selectedUser.value?.userId === person.userId)
        selectedUser.value = { ...selectedUser.value, displayName: name };
      await refreshPeople();
    }, t("administration.display_name_saved"));
  }
  function changeRole(user: Member, role: string, enabled: boolean) {
    confirm(
      enabled
        ? t("administration.copy.grant_this_role")
        : t("administration.copy.remove_this_role"),
      t(
        enabled
          ? "administration.assign_role_notice"
          : "administration.remove_role_notice",
        { person: label(user), role },
      ),
      async () => {
        await graphql(
          enabled
            ? "mutation($user: String!, $role: String!) { administration { assignRoleToUser(userId: $user, roleName: $role) } }"
            : "mutation($user: String!, $role: String!) { administration { unassignRoleFromUser(userId: $user, roleName: $role) } }",
          { user: user.userId, role },
        );
        if (selectedUser.value?.userId === user.userId)
          await refreshUserRoles();
      },
      t("administration.copy.access_updated"),
    );
  }
  function changeStatus(user: Member) {
    confirm(
      user.isActive
        ? t("administration.copy.suspend_this_person")
        : t("administration.copy.restore_access_2"),
      user.isActive
        ? t("administration.copy.value0_will_no_longer_be_able_to_use", {
            value0: label(user),
          })
        : t("administration.copy.value0_will_be_able_to_sign_in_again", {
            value0: label(user),
          }),
      async () => {
        await graphql(
          "mutation($user: String!, $active: Boolean!) { administration { updateUser(userId: $user, isActive: $active) } }",
          { user: user.userId, active: !user.isActive },
        );
        await refreshPeople();
      },
      user.isActive
        ? t("administration.copy.access_suspended")
        : t("administration.copy.access_restored"),
    );
  }
  function resetKey(user: Member) {
    confirm(
      t("administration.copy.reset_this_person_s_passkey"),
      t("administration.copy.value0_must_create_a_new_passkey_after_their", {
        value0: label(user),
      }),
      async () => {
        await graphql(
          "mutation($user: String!) { administration { resetUserPasskeys(userId: $user) } }",
          { user: user.userId },
        );
      },
      t("administration.copy.passkey_reset_a_new_key_will_be_requested"),
    );
  }
  async function saveOrganization() {
    await run(
      async () => {
        await graphql(
          "mutation($name: String!) { administration { updateOrganization(name: $name) } }",
          { name: organizationName.value },
        );
        await refresh();
      },
      t("administration.copy.organization_saved"),
      t("administration.copy.your_organization_name_could_not_be_saved_use"),
    );
  }
  function changeMfa(enabled: boolean) {
    confirm(
      enabled
        ? t("administration.copy.require_a_passkey_for_your_team")
        : t("administration.copy.turn_off_the_passkey_requirement"),
      enabled
        ? t("administration.copy.everyone_will_need_a_passkey_after_signing_in")
        : t("administration.copy.your_team_will_continue_to_sign_in_using"),
      async () => {
        await graphql(
          "mutation($enabled: Boolean!) { administration { setPasskeyMfa(enabled: $enabled) } }",
          { enabled },
        );
        if (enabled) await useSessionState().requirePasskey();
        await refresh();
      },
      t("administration.copy.sign_in_security_updated"),
    );
  }
  async function refresh() {
    const data = await graphql<{ ssoSettings: Settings }>(
      "query { administration { ssoSettings { organization_name: organizationName permission_import: permissionImport passkey_mfa: passkeyMfa connections { connection_id: connectionId domain protocol enabled jit_provision: jitProvision } } } }",
    );
    settings.value = data.ssoSettings;
    organizationName.value = settings.value.organization_name;
  }
  async function run(
    action: () => Promise<void>,
    success: string,
    failureMessage = "We couldn’t complete this request. Please try again or check your administrator access.",
  ) {
    if (busy.value) return false;
    busy.value = true;
    failed.value = false;
    message.value = "";
    try {
      await action();
      if (success) message.value = success;
      return true;
    } catch (error) {
      failed.value = true;
      message.value = formatFailure(error, failureMessage);
      return false;
    } finally {
      busy.value = false;
    }
  }
  async function requestDomain() {
    if (!normalizeDomainInput()) return;
    await run(async () => {
      const data = await graphql<{ requestSsoDomain: Challenge }>(
        "mutation($domain: String!) { administration { requestSsoDomain(domain: $domain) { record value } } }",
        { domain: domain.value },
      );
      challenge.value = data.requestSsoDomain;
    }, t("administration.copy.publish_this_dns_txt_record_then_save_your"));
  }
  async function saveConnection() {
    if (
      !normalizeDomainInput() ||
      (protocol.value === "oidc" && !normalizeIssuerInput())
    )
      return;
    await run(async () => {
      const configuration =
        protocol.value === "oidc"
          ? {
              domain: domain.value,
              oidcIssuer: issuer.value,
              ...(clientId.value || secret.value
                ? {
                    oidcClientId: clientId.value,
                    oidcClientSecret: secret.value,
                  }
                : {}),
              ...(registrationToken.value
                ? { oidcRegistrationToken: registrationToken.value }
                : {}),
              jitProvision: jit.value,
            }
          : {
              domain: domain.value,
              samlMetadata: metadata.value,
              jitProvision: jit.value,
            };
      try {
        await graphql(
          "mutation($configuration: SsoConnectionInput!) { administration { configureSsoConnection(configuration: $configuration) } }",
          { configuration },
        );
        await refresh();
      } finally {
        clientId.value = "";
        secret.value = "";
        registrationToken.value = "";
      }
    }, t("administration.copy.connection_saved_your_verified_email_domain_now_selects"));
  }
  function disable(domain: string) {
    confirm(
      t("administration.copy.disconnect_company_sign_in"),
      t("administration.copy.new_sign_ins_for_value0_will_stop_existing", {
        value0: domain,
      }),
      async () => {
        await graphql(
          "mutation($domain: String!) { administration { disableSsoConnection(domain: $domain) } }",
          { domain },
        );
        await refresh();
      },
      t("administration.copy.new_sign_ins_are_disabled_for_this_domain"),
    );
  }
  async function linkIdentity() {
    await run(async () => {
      await graphql(
        "mutation($domain: String!, $externalSubject: String!, $userId: String!) { administration { linkExternalIdentity(domain: $domain, externalSubject: $externalSubject, userId: $userId) } }",
        {
          domain: linkDomain.value,
          externalSubject: externalSubject.value,
          userId: userId.value,
        },
      );
      externalSubject.value = "";
      userId.value = "";
    }, t("administration.copy.external_identity_linked_to_the_existing_account"));
  }
  onMounted(() =>
    run(async () => {
      await refresh();
      await refreshPeople();
    }, ""),
  );
  return {
    settings,
    challenge,
    busy,
    message,
    failed,
    domain,
    protocol,
    issuer,
    domainError,
    issuerError,
    detectionAddress,
    prefilled,
    detectedProvider,
    detectProvider,
    useDetectedProvider,
    normalizeDomainInput,
    normalizeIssuerInput,
    providerAddressValid,
    reviewConnection,
    clientId,
    secret,
    registrationToken,
    metadata,
    jit,
    linkDomain,
    externalSubject,
    userId,
    organizationName,
    providerStep,
    userSearch,
    users,
    peopleLoaded,
    peopleRefreshing,
    roles,
    assignedRoles,
    peopleAfter,
    rolesAfter,
    roleSearch,
    rolesRefreshing,
    rolesError,
    selectedUser,
    account,
    visibleUsers: users,
    pending,
    confirm,
    applyConfirmed,
    refreshPeople,
    refreshUserRoles,
    openUser,
    closeUser,
    label,
    hasRole,
    changeRole,
    renamePerson,
    changeStatus,
    resetKey,
    saveOrganization,
    changeMfa,
    graphql,
    refresh,
    run,
    requestDomain,
    saveConnection,
    disable,
    linkIdentity,
  };
}

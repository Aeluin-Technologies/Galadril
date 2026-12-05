<script setup lang="ts">
import { toRefs, type UnwrapRef } from "vue";
import type { useAdministration } from "~/composables/useAdministration";

type Controller = Pick<
  UnwrapRef<ReturnType<typeof useAdministration>>,
  | "selectedUser"
  | "renamePerson"
  | "label"
  | "changeStatus"
  | "busy"
  | "account"
  | "message"
  | "pending"
  | "failed"
  | "roleSearch"
  | "roles"
  | "hasRole"
  | "rolesRefreshing"
  | "rolesError"
  | "changeRole"
  | "rolesAfter"
  | "refreshUserRoles"
  | "closeUser"
  | "resetKey"
>;
const props = defineProps<{ controller: Controller }>();
const {
  selectedUser,
  renamePerson,
  label,
  changeStatus,
  busy,
  account,
  message,
  pending,
  failed,
  roleSearch,
  roles,
  hasRole,
  rolesRefreshing,
  rolesError,
  changeRole,
  rolesAfter,
  refreshUserRoles,
  closeUser,
  resetKey,
} = toRefs(props.controller);
</script>
<template>
  <UiDialog
    :open="!!selectedUser"
    :title="
      selectedUser
        ? $t('administration.copy.access_for_value0', {
            value0: label(selectedUser),
          })
        : ''
    "
    @close="closeUser"
  >
    <p
      v-if="message && !pending"
      :role="failed ? 'alert' : 'status'"
      :class="[
        'mb-4 rounded-lg border p-3 text-sm',
        failed
          ? 'border-danger bg-danger-subtle text-danger'
          : 'border-border bg-primary-subtle text-primary-foreground',
      ]"
    >
      {{ message }}
    </p>
    <template v-if="selectedUser">
      <AdministrationDisplayNameForm
        class="mb-6"
        :current-name="label(selectedUser)"
        :busy="busy"
        @save="renamePerson"
      />
      <h3 class="text-sm font-semibold text-foreground">
        {{ $t("administration.copy.roles") }}
      </h3>
      <p class="mt-1 text-xs text-muted">
        {{
          $t(
            "administration.copy.roles_collect_the_access_configured_by_your_organization",
          )
        }}
      </p>
      <label for="person-role-search" class="sr-only">{{
        $t("administration.copy.search_roles")
      }}</label
      ><UiInput
        id="person-role-search"
        v-model="roleSearch"
        type="search"
        :placeholder="$t('administration.copy.find_a_role')"
      />
      <p v-if="rolesRefreshing" role="status" class="mt-4 text-sm text-muted">
        {{ $t("administration.copy.loading_roles") }}
      </p>
      <UiAlert v-if="rolesError" tone="danger" class="mt-4">
        <p>{{ rolesError }}</p>
        <UiButton
          variant="secondary"
          class="mt-2"
          :action="() => refreshUserRoles()"
        >
          {{ $t("administration.copy.try_again") }}
        </UiButton>
      </UiAlert>
      <label v-for="role in roles" :key="role.roleName" class="check"
        ><UiCheckbox
          type="checkbox"
          :checked="hasRole(selectedUser.userId, role.roleName)"
          :disabled="busy || rolesRefreshing || !selectedUser.isActive"
          @click.prevent="
            changeRole(
              selectedUser,
              role.roleName,
              !hasRole(selectedUser.userId, role.roleName),
            )
          "
        />{{ role.displayName || role.roleName }}</label
      >
      <UiButton
        v-if="rolesAfter"
        type="button"
        variant="secondary"
        :disabled="rolesRefreshing || busy"
        :action="() => refreshUserRoles(true)"
        >{{ $t("administration.copy.load_more_roles") }}</UiButton
      >
      <p
        v-if="!roles.length && !rolesRefreshing && !rolesError"
        class="mt-4 rounded-lg bg-canvas p-3 text-sm text-muted"
      >
        {{
          roleSearch.trim()
            ? $t("administration.copy.no_roles_match_your_search")
            : $t("administration.copy.no_roles_have_been_configured_yet")
        }}
      </p>
      <div class="mt-6 border-t border-border pt-4 space-y-3">
        <h3 class="text-sm font-semibold text-foreground">
          {{ $t("administration.copy.account_recovery") }}
        </h3>
        <p class="text-xs text-muted">
          {{
            $t(
              "administration.copy.reset_a_lost_passkey_only_after_verifying_the",
            )
          }}
        </p>
        <UiButton
          type="button"
          variant="secondary"
          :loading="busy"
          :disabled="!selectedUser.isActive"
          @click="resetKey(selectedUser)"
          >{{ $t("administration.copy.reset_passkey") }}</UiButton
        >
      </div></template
    >
    <template #footer
      ><UiButton type="button" variant="secondary" @click="closeUser">{{
        $t("administration.copy.done")
      }}</UiButton
      ><UiButton
        v-if="selectedUser"
        type="button"
        :variant="selectedUser.isActive ? 'danger' : 'primary'"
        :loading="busy"
        :disabled="selectedUser.userId === account?.subject"
        @click="changeStatus(selectedUser)"
        >{{
          selectedUser.isActive
            ? $t("administration.copy.suspend_access")
            : $t("administration.copy.restore_access")
        }}</UiButton
      ></template
    >
  </UiDialog>
</template>

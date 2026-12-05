<script setup lang="ts">
import {
  ArrowDownTrayIcon,
  ArrowLeftIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  KeyIcon,
  PencilSquareIcon,
  XMarkIcon,
} from "@heroicons/vue/24/outline";
import { SpanStatusCode, trace } from "@opentelemetry/api";
import { useEventListener } from "@vueuse/core";
import type { Ref } from "vue";
import type { AccountSession } from "~/composables/useAccount";
import {
  pengoloMutation,
  pengoloOperation,
  pengoloRequest,
} from "~/utils/pengolo-api";
import {
  inspectSigningLayout,
  type SigningPlacement,
  signPdf,
} from "~/utils/pdf-signing";
import { parseSignatureInk } from "~/utils/signature-ink";
import {
  createSigningVault,
  parseSigningVault,
  unlockSigningKey,
} from "~/utils/signing-vault";
import type { SigningScope, SigningVault } from "~/utils/signing-vault";
import {
  enrollSigningPasskey,
  unlockSigningPasskey,
} from "~/utils/signing-passkey";

const props = defineProps<{
  source: Blob;
  name: string;
  fileId: string;
  temporarySession?: string;
}>();
const emit = defineEmits<{ close: [] }>();
const { t, locale } = useI18n();
const { session } = useAccount();
const tracer = trace.getTracer("galadril.dashboard");
const preview = useSigningPreview(props, session, () => {
  password.value = "";
  confirmation.value = "";
  emit("close");
});
const { original, signedUrl } = preview;
const vault = shallowRef<SigningVault | null>();
const fields = shallowRef<Awaited<ReturnType<typeof inspectSigningLayout>>>([]);
const placement = ref<SigningPlacement>();
const step = ref(1);
const signingForm = useId();
const passkeyUnavailable = ref(false);
const checkingPasskey = ref(false);
const marks = shallowRef<
  { id: string; label: string; includeCaption: boolean }[]
>([]);
const selectedField = ref("");
const selectedMark = ref("");
const password = ref("");
const confirmation = ref("");
const enrollPasskey = ref(false);

const busy = ref(false);
const error = ref("");

const supportsPasskey = typeof PublicKeyCredential !== "undefined";
const fieldOptions = computed(() =>
  fields.value.map(({ name }) => ({ label: name, value: name })),
);
const markOptions = computed(() =>
  marks.value.map(({ id, label }) => ({ label, value: id })),
);
const hasVisual = computed(() => !!selectedField.value || !!placement.value);
const placementReady = computed(
  () =>
    !!original.value &&
    vault.value !== undefined &&
    (!hasVisual.value || !!selectedMark.value),
);
const usePasskey = computed(
  () => !!vault.value?.passkey && supportsPasskey && !passkeyUnavailable.value,
);
const canSign = computed(() => placementReady.value && step.value === 2);
const canUsePassword = computed(
  () =>
    canSign.value &&
    !!password.value &&
    (vault.value !== null ||
      ([...password.value].length >= 15 &&
        password.value === confirmation.value)),
);

/** Bound the source bytes and generated download to one document and actor. */
function useSigningPreview(
  input: { source: Blob; fileId: string; temporarySession?: string },
  actor: Readonly<Ref<AccountSession | null>>,
  onRetire: () => void,
) {
  const { source, fileId, temporarySession } = input;
  const controller = new AbortController();
  const { signal } = controller;
  const original = shallowRef<Uint8Array<ArrayBuffer>>();
  const signedUrl = ref("");

  const dispose = () => {
    controller.abort();
    if (signedUrl.value) URL.revokeObjectURL(signedUrl.value);
    signedUrl.value = "";
    original.value = undefined;
  };
  const retire = () => {
    if (signal.aborted) return;
    dispose();
    onRetire();
  };

  watch(
    [
      () => input.source,
      () => input.fileId,
      () => input.temporarySession,
      () => actor.value?.tenant,
      () => actor.value?.subject,
    ],
    retire,
    { flush: "sync" },
  );
  useEventListener("pengolo-access-invalidated", retire);
  onBeforeUnmount(dispose);

  const lease = (scope: SigningScope) => {
    const isCurrent = () =>
      !signal.aborted &&
      actor.value?.tenant === scope.tenant &&
      actor.value?.subject === scope.subject;
    const ensureCurrent = () => {
      if (!isCurrent())
        throw new DOMException("Signing preview retired", "AbortError");
    };
    return {
      isCurrent,
      ensureCurrent,
      publish: (signed: Uint8Array) => {
        ensureCurrent();
        signedUrl.value = URL.createObjectURL(
          new Blob([new Uint8Array(signed)], { type: "application/pdf" }),
        );
      },
    };
  };

  return {
    original,
    signedUrl,
    signal,
    lease,
    async read() {
      return new Uint8Array(await source.arrayBuffer());
    },
    checkAccess: () =>
      pengoloMutation(
        "pengoloDownload",
        { id: fileId, temporarySession },
        signal,
      ),
  };
}
const { signal } = preview;
type SigningLease = ReturnType<typeof preview.lease>;

onMounted(async () => {
  busy.value = true;
  try {
    const [bytes, stored] = await Promise.all([
      preview.read(),
      pengoloRequest<string | null>(
        pengoloOperation("PengoloSigningVault"),
        {},
        signal,
      ),
    ]);
    if (signal.aborted) return;
    const available = await inspectSigningLayout(bytes);
    if (signal.aborted) return;
    const savedMarks = await pengoloRequest<
      { id: string; label: string; includeCaption: boolean }[]
    >(pengoloOperation("PengoloHandwrittenSignatures"), {}, signal);
    if (signal.aborted) return;
    original.value = bytes;
    fields.value = available;
    marks.value = savedMarks;
    selectedField.value = available[0]?.name ?? "";
    placement.value = available[0]?.placement;
    selectedMark.value = savedMarks[0]?.id ?? "";
    vault.value = stored === null ? null : parseSigningVault(stored);
  } catch {
    if (!signal.aborted) error.value = t("documentSigning.unavailable");
  } finally {
    busy.value = false;
  }
});
onBeforeUnmount(() => {
  password.value = "";
  confirmation.value = "";
});

watch(selectedField, (name) => {
  placement.value = fields.value.find(
    (field) => field.name === name,
  )?.placement;
});

async function authenticate() {
  step.value = 2;
  error.value = "";
  if (!usePasskey.value) return;
  checkingPasskey.value = true;
  try {
    passkeyUnavailable.value =
      !(await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable());
  } catch {
    // A probe failure gives no evidence that a credential is absent.
  } finally {
    checkingPasskey.value = false;
  }
}

/** Provision one account vault and wipe the enrollment factor before persisting it. */
const provisionVault = async (
  scope: SigningScope,
  secret: string,
  enroll: boolean,
  lease: SigningLease,
): Promise<SigningVault> => {
  const enrollment = enroll ? await enrollSigningPasskey() : undefined;
  let created: SigningVault;
  try {
    lease.ensureCurrent();
    created = await createSigningVault(scope, secret, enrollment);
  } finally {
    enrollment?.prf.fill(0);
  }
  lease.ensureCurrent();

  const saved = await pengoloRequest<boolean>(
    pengoloOperation("CreatePengoloSigningVault"),
    { envelope: JSON.stringify(created) },
    signal,
  );
  lease.ensureCurrent();
  if (!saved) {
    const existing = await pengoloRequest<string | null>(
      pengoloOperation("PengoloSigningVault"),
      {},
      signal,
    );
    lease.ensureCurrent();
    if (existing) vault.value = parseSigningVault(existing);
    throw new Error("Signing vault already exists");
  }
  vault.value = created;
  return created;
};

interface SigningAppearance {
  field: string;
  mark: string;
  position?: SigningPlacement;
  includeCaption?: boolean;
}

/** Resolve the selected ink and caption using the captured consent. */
const loadAppearance = async (
  selection: SigningAppearance | undefined,
  actor: AccountSession,
  lease: SigningLease,
): Promise<{ visual: Parameters<typeof signPdf>[3]; time: Date }> => {
  if (!selection) return { visual: null, time: new Date() };
  const { field, mark, position, includeCaption } = selection;
  const drawing = await pengoloRequest<string | null>(
    pengoloOperation("PengoloHandwrittenSignatureTrace"),
    { id: mark },
    signal,
  );
  if (!drawing) throw new Error("Signature drawing unavailable");
  lease.ensureCurrent();

  const profile = includeCaption
    ? await pengoloRequest<{
        firstName: string;
        lastName: string;
        email: string;
      }>(pengoloOperation("PengoloDocumentProfile"), {}, signal)
    : undefined;
  lease.ensureCurrent();
  const signerName = profile
    ? [profile.firstName, profile.lastName]
        .map((part) => part.trim())
        .filter(Boolean)
        .join(" ") ||
      profile.email.trim() ||
      (actor.displayName?.includes("@") ? actor.displayName.trim() : "")
    : "";
  const time = new Date();
  const caption = signerName
    ? [
        t("documentSigning.signedBy", { name: signerName }),
        t("documentSigning.signedOn", {
          date: new Intl.DateTimeFormat(locale.value, {
            dateStyle: "short",
            timeStyle: "short",
          }).format(time),
        }),
      ]
    : undefined;
  return {
    visual: {
      field,
      placement: position,
      ...parseSignatureInk(drawing),
      caption,
    },
    time,
  };
};

/** Apply one consent to the displayed bytes and chosen appearance. */
const confirmSigning = async () => {
  const passkey = usePasskey.value;
  const bytes = original.value;
  const actor = session.value;
  let enrolled = vault.value;
  if (
    signal.aborted ||
    busy.value ||
    checkingPasskey.value ||
    signedUrl.value ||
    !actor ||
    !bytes ||
    !canSign.value ||
    enrolled === undefined ||
    (passkey ? !enrolled?.passkey : !canUsePassword.value)
  )
    return;
  const scope = { tenant: actor.tenant, subject: actor.subject };
  const lease = preview.lease(scope);
  const enroll = enrollPasskey.value;
  const mark = selectedMark.value;
  const position = placement.value;
  const selection: SigningAppearance | undefined = hasVisual.value
    ? {
        field: selectedField.value,
        mark,
        position: position && { page: position.page, rect: [...position.rect] },
        includeCaption: marks.value.find((item) => item.id === mark)
          ?.includeCaption,
      }
    : undefined;
  let secret = password.value;
  let prf: Uint8Array<ArrayBuffer> | undefined;
  password.value = "";
  confirmation.value = "";
  busy.value = true;
  error.value = "";
  let errorKey = "documentSigning.failed";
  const span = tracer.startSpan("document.sign");
  try {
    if (!enrolled) {
      // The first setup would persist account state before the final access check.
      await preview.checkAccess();
      lease.ensureCurrent();
      errorKey = "documentSigning.setupFailed";
      enrolled = await provisionVault(scope, secret, enroll, lease);
      lease.ensureCurrent();
    }
    errorKey = "documentSigning.unlockFailed";
    if (passkey && enrolled.passkey) {
      prf = await unlockSigningPasskey(enrolled.passkey);
      lease.ensureCurrent();
    }
    const key = await unlockSigningKey(
      scope,
      enrolled,
      prf ? { prf } : { password: secret },
    );
    secret = "";
    prf?.fill(0);
    prf = undefined;
    lease.ensureCurrent();
    errorKey = "documentSigning.failed";
    // Access can change while the authenticator or key setup is running.
    await preview.checkAccess();
    lease.ensureCurrent();
    const { visual, time } = await loadAppearance(selection, actor, lease);
    lease.ensureCurrent();
    const signed = await signPdf(bytes, enrolled, key, visual, time);
    lease.publish(signed);
    step.value = 3;
    span.setStatus({ code: SpanStatusCode.OK });
  } catch (failure) {
    if (
      lease.isCurrent() &&
      passkey &&
      errorKey === "documentSigning.unlockFailed" &&
      failure instanceof DOMException &&
      ["NotSupportedError", "NotFoundError"].includes(failure.name)
    ) {
      passkeyUnavailable.value = true;
    }
    span.setStatus({ code: SpanStatusCode.ERROR });
    if (lease.isCurrent()) error.value = t(errorKey);
  } finally {
    secret = "";
    prf?.fill(0);
    busy.value = false;
    span.end();
  }
};

function back() {
  step.value = 1;
  password.value = "";
  confirmation.value = "";
  error.value = "";
}

function downloadSigned() {
  if (!signedUrl.value) return;
  const link = document.createElement("a");
  link.href = signedUrl.value;
  link.download = props.name.replace(/\.pdf$/i, "") + "-signed.pdf";
  link.click();
}
</script>

<template>
  <UiDialog
    :open="true"
    :size="step === 1 ? 'wide' : 'default'"
    :title="$t('documentSigning.title')"
    :description="name"
    :dismissible="!busy || !original"
    @close="emit('close')"
  >
    <p v-if="busy && !original" role="status">
      {{ $t("documentSigning.loading") }}
    </p>
    <div
      v-if="step === 1 && original"
      class="grid gap-4 md:grid-cols-[14rem_minmax(0,1fr)]"
    >
      <div class="space-y-3">
        <h3 class="font-semibold">{{ $t("documentSigning.placement") }}</h3>
        <p class="text-sm text-muted">
          {{ $t("documentSigning.placementHelp") }}
        </p>
        <UiSelect
          v-if="fields.length > 1"
          v-model="selectedField"
          :label="$t('documentSigning.field')"
          :options="fieldOptions"
        />
        <UiSelect
          v-if="marks.length"
          v-model="selectedMark"
          :label="$t('documentSigning.mark')"
          :options="markOptions"
        />
        <p v-else class="text-sm text-muted">
          {{ $t("documentSigning.noMark") }}
        </p>
        <UiButton
          v-if="placement && !selectedField"
          variant="ghost"
          @click="placement = undefined"
        >
          <XMarkIcon aria-hidden="true" />{{
            $t("documentSigning.clearPlacement")
          }}
        </UiButton>
        <p v-if="!hasVisual" class="text-sm text-muted">
          {{ $t("documentSigning.invisible") }}
        </p>
      </div>
      <AiSigningPlacement
        v-model="placement"
        :bytes="original"
        :editable="marks.length > 0"
      />
    </div>
    <form
      v-if="step === 2"
      :id="signingForm"
      class="space-y-4"
      @submit.prevent="confirmSigning"
    >
      <p class="text-sm text-muted">{{ $t("documentSigning.consent") }}</p>
      <p v-if="usePasskey" class="text-sm text-muted">
        {{ $t("documentSigning.passkeyRequired") }}
      </p>
      <template v-else>
        <UiInput
          v-model="password"
          type="password"
          :label="$t('documentSigning.password')"
          :autocomplete="vault ? 'current-password' : 'new-password'"
          :disabled="busy || checkingPasskey"
        />
        <template v-if="!vault">
          <UiInput
            v-model="confirmation"
            type="password"
            :label="$t('documentSigning.confirmPassword')"
            autocomplete="new-password"
            :help="$t('documentSigning.passwordHelp')"
            :disabled="busy"
          />
          <UiCheckbox
            v-if="supportsPasskey"
            v-model="enrollPasskey"
            :label="$t('documentSigning.enablePasskey')"
            :disabled="busy"
          />
        </template>
      </template>
    </form>
    <p v-if="step === 3" role="status" class="flex items-center gap-2">
      <CheckCircleIcon class="size-5 text-success" aria-hidden="true" />
      {{ $t("documentSigning.complete") }}
    </p>
    <UiAlert v-if="error" tone="danger">{{ error }}</UiAlert>
    <template #footer>
      <UiButton
        v-if="step === 2"
        variant="secondary"
        :disabled="busy"
        @click="back"
      >
        <ArrowLeftIcon aria-hidden="true" />{{ $t("documentSigning.back") }}
      </UiButton>
      <UiButton v-else variant="secondary" @click="emit('close')">
        {{ $t(step === 1 ? "actions.cancel" : "actions.close") }}
      </UiButton>
      <UiButton
        v-if="step === 1"
        :disabled="!placementReady"
        @click="authenticate"
      >
        {{ $t("documentSigning.continue")
        }}<ArrowRightIcon aria-hidden="true" />
      </UiButton>
      <UiButton
        v-else-if="step === 2"
        type="submit"
        :form="signingForm"
        :loading="busy"
        :disabled="checkingPasskey || (usePasskey ? !canSign : !canUsePassword)"
      >
        <KeyIcon v-if="usePasskey" aria-hidden="true" /><PencilSquareIcon
          v-else
          aria-hidden="true"
        />
        {{
          $t(
            usePasskey
              ? "documentSigning.signWithPasskey"
              : "documentSigning.sign",
          )
        }}
      </UiButton>
      <UiButton v-else @click="downloadSigned">
        <ArrowDownTrayIcon aria-hidden="true" />{{
          $t("documentSigning.downloadSigned")
        }}
      </UiButton>
    </template>
  </UiDialog>
</template>

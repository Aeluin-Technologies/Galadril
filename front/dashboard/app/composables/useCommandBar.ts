import { useEventListener } from "@vueuse/core";
import { useCommandPaletteHistory } from "~/composables/useCommandPaletteHistory";
import {
  useCommandPaletteSearch,
  type SearchHit,
} from "~/composables/useCommandPaletteSearch";
import { uploadDestinations, type Destination } from "~/services/ingestion";
import { useOnboardingStore } from "~/stores/useOnboarding";
import { usePengoloSearch } from "~/stores/usePengoloSearch";
import { usePengoloUi } from "~/stores/usePengoloUi";
import {
  navigationEntries,
  searchNavigation,
  mergeNavigation,
} from "~/utils/navigation-search.ts";
import {
  BoltIcon,
  DocumentTextIcon,
  PlusCircleIcon,
  CloudArrowUpIcon,
  ClockIcon,
  SparklesIcon,
  ChatBubbleLeftRightIcon,
  Cog6ToothIcon,
} from "@heroicons/vue/24/outline";

const searchWords = (input: string) =>
  input
    .normalize("NFKD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase()
    .match(/[\p{Letter}\p{Number}]+/gu) ?? [];

export const useCommandBarLogic = (
  emit: (event: "select", item: SearchHit) => void,
) => {
  const { t, locale } = useI18n();

  const isCommandOpen = useState<boolean>("global-command-bar", () => false);
  const { administrator, session } = useAccount();
  const route = useRoute();
  const { entries: extensionEntries } = useNuxtApp().$extensionUi;
  const conversations = usePengoloSearch();
  const pengoloUi = usePengoloUi();

  const inputRef = ref<HTMLInputElement | null>(null);
  const activeIndex = ref(0);

  const { commandHistory, pushQueryToHistory, removeHistoryItem } =
    useCommandPaletteHistory();
  const {
    searchQuery,
    isLoading,
    rawSearchResults,
    remoteNavigation,
    hasMore,
    loadMore,
    searchFailed,
  } = useCommandPaletteSearch();
  const { beginUpload, invalidateRequest, ...upload } = useCommandBarUpload();
  let viewVersion = 0;

  const navigationContext = computed(() => ({
    administrator: administrator.value,
    locale: locale.value,
  }));
  const command = (entry: ReturnType<typeof navigationEntries>[number]) => ({
    ...entry,
    type: entry.kind === "action" ? "Action" : "Page",
    icon:
      entry.kind === "action"
        ? PlusCircleIcon
        : entry.id === "documents" || entry.id === "library"
          ? DocumentTextIcon
          : BoltIcon,
    isStaticAction: true as const,
    isUploadAction: false as const,
    isHistoryItem: false as const,
  });
  const uploadAction = computed(() => ({
    label: t("command_palette.commands.upload.label"),
    description: t("command_palette.commands.upload.description"),
    type: t("command_palette.commands.upload.type"),
    icon: CloudArrowUpIcon,
    isStaticAction: true as const,
    isUploadAction: true as const,
    isHistoryItem: false as const,
  }));
  const defaultQuickActions = computed(() => [
    ...navigationEntries(navigationContext.value).map(command),
    uploadAction.value,
  ]);

  /** Use the current session's authorized settings entries only. */
  const extensionSettings = computed(() => {
    const terms = searchWords(searchQuery.value);
    if (!terms.length) return [];

    const configure = t("marketplace.configure");
    const configuration = t("marketplace.configuration");
    return extensionEntries.value.flatMap(({ entry, release }) => {
      if (entry.kind !== "settings") return [];
      const { capabilityId, version } = release;
      const keywords = searchWords(
        `${capabilityId} ${entry.title} ${configure} ${configuration}`,
      );
      if (
        !terms.every((term) => keywords.some((word) => word.startsWith(term)))
      )
        return [];

      return {
        label: `${configure} · ${entry.title}`,
        description: capabilityId,
        type: t("marketplace.plugin"),
        icon: Cog6ToothIcon,
        isStaticAction: true as const,
        extensionRoute: {
          path: "/marketplace",
          query: {
            view: "installations",
            plugin: capabilityId,
            version,
            configure: entry.id,
          },
        },
      };
    });
  });

  /** Only approved, concrete study routes may become navigation commands. */
  const studyCommands = computed(() => {
    const terms = searchWords(searchQuery.value);
    if (!terms.length) return [];
    const language = locale.value.startsWith("fr") ? "fr" : "en";
    return extensionEntries.value.flatMap(({ entry, release }) => {
      const path = entry.route;
      if (!entry.studies || !path || path.includes(":")) return [];
      return entry.studies.flatMap((study) => {
        const name = study.title[language];
        const words = searchWords(
          `${release.capabilityId} ${entry.title} ${name}`,
        );
        if (!terms.every((term) => words.some((word) => word.startsWith(term))))
          return [];
        return {
          label: `${t("extensionStudy.topic")} · ${name}`,
          description: release.capabilityId,
          type: t("marketplace.plugin"),
          icon: DocumentTextIcon,
          isStaticAction: true,
          extensionRoute: { path, query: { study: study.id } },
        };
      });
    });
  });

  const visibleItems = computed(() => {
    const query = searchQuery.value.trim();
    if (!query) {
      return [...commandHistory.value, ...defaultQuickActions.value];
    }

    const shortcuts = mergeNavigation(
      searchNavigation(query, navigationContext.value),
      remoteNavigation.value,
    ).map(command);
    const upload = uploadAction.value;
    const normalized = query.toLowerCase();
    const showUpload =
      upload.label.toLowerCase().includes(normalized) ||
      ["upload", "importer", "téléverser"].includes(normalized);
    return [
      ...extensionSettings.value,
      ...shortcuts,
      ...studyCommands.value,
      ...(showUpload ? [upload] : []),
      ...conversations.search(query),
      ...rawSearchResults.value,
    ];
  });

  type CommandItem = (typeof visibleItems.value)[number];

  const getHitIcon = (item: CommandItem) => {
    if ("isStaticAction" in item) return item.icon;
    if ("isHistoryItem" in item) return ClockIcon;

    switch (item.kind) {
      case "chat":
      case "message":
        return ChatBubbleLeftRightIcon;
      case "entity_state":
        return BoltIcon;
      case "event":
        return DocumentTextIcon;
      case "embedding":
        return SparklesIcon;
      default:
        return BoltIcon;
    }
  };

  const formatHitPayload = (item: CommandItem) => {
    if ("isStaticAction" in item) {
      return {
        label: item.label,
        description: item.description,
        type: item.type,
      };
    }
    if ("isHistoryItem" in item) {
      return {
        label: item.label,
        description: t(item.description),
        type: t("command_palette.item_types.recent"),
      };
    }

    if ("label" in item) {
      return {
        label: item.label,
        description:
          item.description ||
          (locale.value.startsWith("fr")
            ? "Conversation déjà chargée"
            : "Already loaded conversation"),
        type:
          item.kind === "chat"
            ? locale.value.startsWith("fr")
              ? "Conversation locale"
              : "Loaded chat"
            : t("command_palette.item_types.message"),
      };
    } else if (item.kind === "entity_state") {
      return {
        label: `${t("command_palette.item_types.entity")}: ${item.entityId}`,
        description: `${t("command_palette.item_types.state_properties")}: ${item.entityId}`,
        type: t("command_palette.item_types.entity"),
      };
    } else if (item.kind === "event") {
      return {
        label: `${t("command_palette.item_types.event")}: ${item.eventType}`,
        description: `ID: ${item.eventId} • ${t("command_palette.item_types.time")}: ${new Date(item.eventTimeMs === undefined ? NaN : (item.eventTimeMs ?? 0)).toLocaleTimeString()}`,
        type: t("command_palette.item_types.event"),
      };
    } else {
      return {
        label: `${t("command_palette.item_types.vector_match")} [${item.modality}]`,
        description: `${t("command_palette.item_types.distance")}: ${((item.score === undefined ? NaN : (item.score ?? 0)) * 100).toFixed(1)}% • ${t("command_palette.item_types.entity")}: ${item.entityId}`,
        type: t("command_palette.item_types.embedding"),
      };
    }
  };

  const closeCommand = () => {
    isCommandOpen.value = false;
  };

  const retireView = () => {
    viewVersion++;
    searchQuery.value = "";
    invalidateRequest();
  };

  const handleRemoveHistory = (index: number) => {
    removeHistoryItem(index);
    if (activeIndex.value >= visibleItems.value.length) {
      activeIndex.value = Math.max(0, visibleItems.value.length - 1);
    }
  };

  const selectItem = async (item: CommandItem | undefined) => {
    if (
      !isCommandOpen.value ||
      !item ||
      !visibleItems.value.some((entry) => entry === item)
    )
      return;

    if ("isHistoryItem" in item && item.isHistoryItem) {
      searchQuery.value = item.label;
      return;
    }
    if ("isUploadAction" in item && item.isUploadAction) {
      await beginUpload(closeCommand);
      return;
    }

    const selectionView = viewVersion;
    if ("extensionRoute" in item) {
      await navigateTo(item.extensionRoute);
      if (selectionView === viewVersion) closeCommand();
      return;
    }

    if (
      searchQuery.value.trim() &&
      !extensionSettings.value.length &&
      !studyCommands.value.length
    ) {
      pushQueryToHistory(searchQuery.value);
    }

    if ("href" in item && item.href) {
      if (item.kind === "chat" || item.kind === "message") {
        await pengoloUi.prepareStoredChat();
        if (selectionView !== viewVersion) return;
      }
      await navigateTo(item.href);
      if (
        item.kind === "message" &&
        "messageId" in item &&
        typeof item.messageId === "string"
      ) {
        await nextTick();
        const target = document.getElementById(`p-message-${item.messageId}`);
        target?.scrollIntoView({ block: "center" });
        target?.focus({ preventScroll: true });
      }
    } else if ("entityId" in item && item.entityId) {
      await navigateTo(`/explorer/entity/${item.entityId}`);
    } else if (!("label" in item)) {
      emit("select", item);
    }
    if (selectionView === viewVersion) closeCommand();
  };

  const handleKeyDown = (e: KeyboardEvent) => {
    if (!isCommandOpen.value || e.isComposing) return;

    if (e.key === "Escape") {
      e.preventDefault();
      closeCommand();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      activeIndex.value =
        (activeIndex.value + 1) % Math.max(1, visibleItems.value.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      activeIndex.value =
        (activeIndex.value - 1 + visibleItems.value.length) %
        Math.max(1, visibleItems.value.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      void selectItem(visibleItems.value[activeIndex.value]);
    }
  };

  useEventListener("pengolo-access-invalidated", closeCommand);
  onBeforeUnmount(retireView);

  watch(searchQuery, () => {
    activeIndex.value = 0;
  });
  watch(administrator, retireView, { flush: "sync" });
  watch(
    [
      () => session.value?.tenant,
      () => session.value?.subject,
      () => route.fullPath,
      locale,
    ],
    closeCommand,
    { flush: "sync" },
  );
  watch(
    isCommandOpen,
    (open) => {
      if (!open) {
        retireView();
        return;
      }
      activeIndex.value = 0;
    },
    { flush: "sync" },
  );

  return {
    isCommandOpen,
    inputRef,
    activeIndex,
    searchQuery,
    isLoading,
    hasMore,
    loadMore,
    searchFailed,
    visibleItems,
    commandHistory,
    ...upload,
    closeCommand,
    handleKeyDown,
    selectItem,
    handleRemoveHistory,
    getHitIcon,
    formatHitPayload,
  };
};

function useCommandBarUpload() {
  const { t } = useI18n();
  const onboarding = useOnboardingStore();
  const isStagingModalOpen = ref(false);
  const activeStagingData = shallowRef<Destination[]>([]);
  const localAlertMessage = ref<string | null>(null);
  let pending: AbortController | undefined;

  const invalidateRequest = () => {
    pending?.abort();
    pending = undefined;
    localAlertMessage.value = null;
  };

  const beginUpload = async (onReady: () => void) => {
    if (pending) return;
    const request = new AbortController();
    pending = request;
    localAlertMessage.value = null;

    try {
      const destinations = await uploadDestinations(request.signal);
      if (pending !== request) return;
      activeStagingData.value = destinations.filter(
        (item) =>
          item.scope === "pipeline" ||
          (item.scope === "library" && !item.metadata.length),
      );
      if (!activeStagingData.value.length) throw new Error();
      isStagingModalOpen.value = true;
      onReady();
    } catch {
      if (pending === request) {
        localAlertMessage.value = t(
          "command_palette.errors.insufficient_privileges",
        );
      }
    } finally {
      if (pending === request) pending = undefined;
    }
  };

  const { session } = useAccount();
  const reset = () => {
    invalidateRequest();
    isStagingModalOpen.value = false;
    activeStagingData.value = [];
  };
  useEventListener(window, "pengolo-access-invalidated", reset);
  watch([() => session.value?.subject, () => session.value?.tenant], reset, {
    flush: "sync",
  });
  const onUploadSuccess = () => {
    if (!onboarding.hasIngestedData) {
      onboarding.setStepCompleted("ingest");
    }
  };

  return {
    activeStagingData,
    isStagingModalOpen,
    localAlertMessage,
    beginUpload,
    invalidateRequest,
    onUploadSuccess,
  };
}

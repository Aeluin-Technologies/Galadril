import type { Destination } from "~/services/ingestion";
import { usePengoloUi } from "~/stores/usePengoloUi";
import { useUploads } from "~/stores/useUploads";
import { usePengoloAgents } from "~/stores/usePengoloAgents";
import { usePengoloProjects } from "~/stores/usePengoloProjects";
import { libraryTransfer, documentTarget } from "~/services/libraryTransfer";
import { UploadError } from "~/services/upload";
import { defineStore } from "pinia";
import { librarySnapshot } from "~/utils/pengolo-library";
import { createRequestCache, executionContexts } from "~/utils/pengolo";
import {
  pengoloMutation,
  pengoloRequest,
  pengoloOperation,
  type FileRecord,
  type DocumentPage,
} from "~/utils/pengolo-api";

export const usePengoloLibrary = defineStore("pengoloLibrary", () => {
  const items = ref<FileRecord[]>([]);
  const loading = ref(false);
  const uploads = useUploads();
  const ui = usePengoloUi();
  watch(
    () => ui.temporarySession,
    (_, previous) => {
      if (previous) uploads.clearTemporary();
    },
    { flush: "sync" },
  );
  const projects = usePengoloProjects();
  const agents = usePengoloAgents();
  const { session } = useAccount();
  const after = ref<string | null>(null);
  const matches = ref<DocumentPage | null>(null);
  const cache = createRequestCache<{
    items: FileRecord[];
    after: string | null;
  }>();
  let selection = "";
  let loadEpoch = 0;
  let identityEpoch = 0;
  let contentSearch: Parameters<typeof searchContents>[0] | null = null;
  let selectedProject: string | null = null;
  let selectedSearch = "";
  async function load(
    projectId: string | null = null,
    search = "",
    more = false,
  ) {
    const epoch = ++loadEpoch;
    contentSearch = null;
    selection = JSON.stringify([projectId, search]);
    selectedProject = projectId;
    selectedSearch = search;
    loading.value = true;
    matches.value = null;
    try {
      const variables = {
        project: projectId,
        search,
        after: more ? after.value : null,
      };
      const page = await cache.get(JSON.stringify(variables), () =>
        pengoloRequest<{ items: FileRecord[]; after: string | null }>(
          pengoloOperation("Library"),
          variables,
        ),
      );
      if (epoch !== loadEpoch) return;
      items.value = more
        ? [
            ...items.value,
            ...page.items.filter(
              (item) => !items.value.some((old) => old.id === item.id),
            ),
          ]
        : page.items;
      after.value = page.after;
    } finally {
      if (epoch === loadEpoch) loading.value = false;
    }
  }
  async function searchContents(input: {
    query: string;
    projectId: string | null;
    mode: string;
    mimeTypes: string[];
    minSimilarity: number;
    minRelevance: number;
  }) {
    const epoch = ++loadEpoch;
    contentSearch = input;
    selectedProject = input.projectId;
    matches.value = null;
    items.value = [];
    after.value = null;
    loading.value = true;
    try {
      const page = await pengoloRequest<DocumentPage>(
        pengoloOperation("DocumentSearch"),
        { input },
      );
      if (epoch !== loadEpoch) return;
      matches.value = page;
      items.value = Array.from(
        new Map(page.hits.map((hit) => [hit.file.id, hit.file])).values(),
      );
    } finally {
      if (epoch === loadEpoch) loading.value = false;
    }
  }
  async function index(id: string) {
    const identity = identityEpoch;
    await pengoloRequest<boolean>(pengoloOperation("IndexDocument"), { id });
    if (identity !== identityEpoch) return;
    cache.clear();
    const file = items.value.find((item) => item.id === id);
    if (file) file.data.indexing = { stage: "queued", percent: 0 };
  }
  async function refreshCurrent() {
    cache.clear();
    const epoch = ++loadEpoch;
    const current = () => epoch === loadEpoch;
    try {
      if (contentSearch) {
        const page = await pengoloRequest<DocumentPage>(
          pengoloOperation("DocumentSearch"),
          { input: contentSearch },
        );
        if (!current()) return;
        matches.value = page;
        items.value = Array.from(
          new Map(page.hits.map((hit) => [hit.file.id, hit.file])).values(),
        );
      } else {
        const page = await librarySnapshot(
          Math.ceil(items.value.length / 50),
          (after) =>
            pengoloRequest<{ items: FileRecord[]; after: string | null }>(
              pengoloOperation("Library"),
              { project: selectedProject, search: selectedSearch, after },
            ),
          current,
        );
        if (!page) return;
        items.value = page.items;
        after.value = page.after;
      }
    } finally {
      if (current()) loading.value = false;
    }
  }

  const destination = async (
    projectId: string | null,
    temporary: boolean,
    attachment: boolean,
  ) => {
    const targets = await uploads.documents();
    const context = projects.items.find((item) => item.id === projectId)?.data
      .executionContext;
    const privateProject =
      !!context &&
      executionContexts(agents.catalog).find(
        (item) => item.id === context || item.aliases.includes(context),
      )?.privacy === "pseudonymized";
    return documentTarget(
      targets,
      projectId,
      temporary,
      privateProject,
      attachment,
    );
  };
  const plan = (
    target: Destination,
    projectId: string | null,
    temporarySession: string | null,
    attached?: (file: FileRecord) => void,
  ) => {
    const owner = session.value?.subject;
    const tenant = session.value?.tenant;
    const current = () =>
      owner === session.value?.subject && tenant === session.value?.tenant;
    if (!owner || !tenant) throw new UploadError("denied");
    return libraryTransfer(target, {
      owner,
      projectId,
      temporarySession,
      onReady: (ready) => {
        if (!current()) return;
        cache.clear();
        if (
          !temporarySession &&
          selection === JSON.stringify([projectId, ""]) &&
          !items.value.some((item) => item.id === ready.id)
        )
          items.value.unshift(ready);
        uploads.observe(ready);
        attached?.(ready);
      },
    });
  };
  const upload = async (
    file: File,
    projectId: string | null,
    temporarySession: string | null = null,
    attached?: (file: FileRecord) => void,
    attachment = false,
  ) => {
    const identity = session.value;
    const target = await destination(projectId, !!temporarySession, attachment);
    if (
      !identity ||
      identity.tenant !== session.value?.tenant ||
      identity.subject !== session.value?.subject ||
      (temporarySession && temporarySession !== ui.temporarySession)
    )
      throw new UploadError("cancelled");
    await uploads.submit(
      file,
      plan(target, projectId, temporarySession, attached),
    );
  };
  const personalPlan = (target: Destination, onReady: () => void) => {
    if (target.scope !== "library" || target.metadata.length)
      throw new UploadError("contract");
    return plan(target, null, null, onReady);
  };
  watch(
    () =>
      items.value.map((item) => [
        item.id,
        item.data.indexing?.stage,
        item.data.retrieval?.status,
      ]),
    () => items.value.forEach(uploads.observe),
    { flush: "post" },
  );
  async function remove(id: string, temporarySession: string | null = null) {
    const identity = identityEpoch;
    await pengoloMutation("deletePengoloFile", { id, temporarySession });
    if (identity !== identityEpoch)
      throw new Error("Workspace identity changed");
    cache.clear();
    items.value = items.value.filter((item) => item.id !== id);
  }
  async function download(id: string, temporarySession: string | null = null) {
    const identity = identityEpoch;
    const result = await pengoloMutation<{ url: string }>("pengoloDownload", {
      id,
      temporarySession,
    });
    if (identity !== identityEpoch)
      throw new Error("Workspace identity changed");
    return result;
  }
  function clear() {
    identityEpoch++;
    loadEpoch++;
    selection = "";
    contentSearch = null;
    loading.value = false;
    cache.clear();
    items.value = [];
    matches.value = null;
    after.value = null;
  }
  return {
    items,
    loading,
    destination,
    personalPlan,
    after,
    load,
    upload,
    remove,
    download,
    clear,
    matches,
    searchContents,
    index,
    refreshCurrent,
  };
});

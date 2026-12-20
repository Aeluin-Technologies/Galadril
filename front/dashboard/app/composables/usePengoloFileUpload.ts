import { UploadError } from "~/services/upload";
import { usePengoloUi } from "~/stores/usePengoloUi";
import { usePengoloLibrary } from "~/stores/usePengoloLibrary";
import { usePengoloProjects } from "~/stores/usePengoloProjects";
import { usePengoloChats } from "~/stores/usePengoloChats";

export function usePengoloFileUpload() {
  const ui = usePengoloUi(),
    library = usePengoloLibrary(),
    projects = usePengoloProjects();
  const { t } = useI18n();
  const chats = usePengoloChats();
  const account = useAccount();
  async function attach(files: readonly File[]) {
    const version = ui.draftVersion,
      temporary = ui.temporary;
    const chat = chats.active?.id,
      project = ui.projectId;
    const current = () =>
      version === ui.draftVersion &&
      temporary === ui.temporary &&
      chat === chats.active?.id &&
      project === ui.projectId;
    const scope =
      temporary ||
      projects.items.find((item) => item.id === ui.projectId)?.data
        .contextMode === "personal"
        ? null
        : ui.projectId;
    if (files.length + ui.files.length + ui.pendingFiles > 8) {
      ui.error = t("pengolo.copy.a_message_supports_up_to_eight_files");
      return;
    }
    if (temporary && !ui.temporarySession)
      ui.temporarySession = crypto.randomUUID().replaceAll("-", "");
    const session = temporary ? ui.temporarySession : null;
    await Promise.all(
      files.map(async (file) => {
        ui.pendingFiles++;
        try {
          await library.upload(
            file,
            scope,
            session,
            (ready) => {
              if (
                current() &&
                (!temporary || ui.temporarySession === session) &&
                ui.files.length < 8 &&
                !ui.files.some((item) => item.id === ready.id)
              )
                ui.files.push(ready);
            },
            true,
          );
        } catch (error) {
          if (current()) report(error);
        } finally {
          if (version === ui.draftVersion)
            ui.pendingFiles = Math.max(0, ui.pendingFiles - 1);
        }
      }),
    );
  }
  async function importFiles(files: readonly File[], projectId: string | null) {
    const session = account.session.value;
    const current = () =>
      session?.tenant === account.session.value?.tenant &&
      session?.subject === account.session.value?.subject;
    if (files.length > 32) {
      ui.error = t("transfers.errors.limit");
      return;
    }
    await Promise.all(
      files.map(async (file) => {
        try {
          await library.upload(file, projectId);
        } catch (error) {
          if (current()) report(error);
        }
      }),
    );
  }
  const report = (error: unknown) => {
    if (!(error instanceof UploadError)) ui.error = t("transfers.unavailable");
    else if (error.issue === "limit" || error.issue === "contract")
      ui.error = t("transfers.errors." + error.issue);
  };
  return { attach, importFiles };
}

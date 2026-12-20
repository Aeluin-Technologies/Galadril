import { usePengoloLibrary } from "~/stores/usePengoloLibrary";
import { useEventListener } from "@vueuse/core";

/** Picker hints are disposable. Every submitted batch resolves the current contract again. */
export const useUploadFormats = (
  project: () => string | null,
  temporary: () => boolean,
  enabled: () => boolean,
  attachment = false,
) => {
  const library = usePengoloLibrary();
  const { session } = useAccount();
  const accept = ref("");
  const description = ref("");
  const active = ref(true);
  let generation = 0;
  const reset = () => {
    generation++;
    accept.value = "";
    description.value = "";
  };
  useEventListener(window, "pengolo-access-invalidated", reset);
  onDeactivated(() => {
    active.value = false;
  });
  onActivated(() => {
    active.value = true;
  });
  onBeforeUnmount(reset);
  watch(
    [
      project,
      temporary,
      enabled,
      active,
      () => session.value?.tenant,
      () => session.value?.subject,
    ],
    async () => {
      reset();
      if (!enabled() || !active.value || !session.value) return;
      const token = generation;
      try {
        const target = await library.destination(
          project(),
          temporary(),
          attachment,
        );
        if (token !== generation) return;
        const formats = target.formats
          .flatMap((format) =>
            format.extensions?.length
              ? format.extensions.map((ext) => "." + ext)
              : [format.mime],
          )
          .join(", ");
        accept.value = formats;
        description.value = [target.destination, formats].join(" · ");
      } catch {
        if (token === generation) reset();
      }
    },
    { immediate: true },
  );
  return { accept, description };
};

import { trace, SpanStatusCode } from "@opentelemetry/api";

/** Extension payloads bypass Apollo caching and never enter telemetry attributes. */
export function useExtensionApi(
  capabilityId: string,
  version: string,
  revision: string,
) {
  const { releases, refresh } = useNuxtApp().$extensionUi;
  const active = computed(() =>
    releases.value.find(
      (item) =>
        item.capabilityId === capabilityId &&
        item.version === version &&
        item.revision === revision,
    ),
  );
  const controllers = new Set<AbortController>();
  function cancel() {
    for (const controller of controllers) controller.abort();
    controllers.clear();
  }
  watch(
    active,
    () => {
      if (!active.value) cancel();
    },
    { flush: "sync" },
  );
  onBeforeUnmount(cancel);
  onDeactivated(cancel);
  async function operation(request: Record<string, unknown>): Promise<unknown> {
    if (
      !active.value ||
      typeof request.operation !== "string" ||
      !active.value.frontend.actions.includes(request.operation)
    )
      throw new Error("FORBIDDEN");
    const controller = new AbortController();
    controllers.add(controller);
    const span = trace
      .getTracer("galadril.dashboard")
      .startSpan("extension.request");
    try {
      const response = await $fetch<{
        data?: { extensionOperation: unknown };
        errors?: Array<{ extensions?: { code?: string } }>;
      }>("/graphql", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        retry: 0,
        signal: controller.signal,
        timeout: 190000,
        body: {
          query:
            "mutation Extension($capabilityId:String!,$version:String!,$revision:String!,$request:JSON!){extensionOperation(capabilityId:$capabilityId,version:$version,revision:$revision,request:$request)}",
          variables: {
            capabilityId,
            version,
            revision,
            request: JSON.stringify(request),
          },
        },
      });
      if (controller.signal.aborted || !active.value)
        throw new Error("FORBIDDEN");
      if (response.errors?.length) void refresh();
      if (response.errors?.length || !response.data)
        throw new Error(
          response.errors?.some(
            (error) => error.extensions?.code === "FORBIDDEN",
          )
            ? "FORBIDDEN"
            : response.errors?.some(
                  (error) => error.extensions?.code === "AUTHENTICATION_FAILED",
                )
              ? "AUTHENTICATION_FAILED"
              : "EXTENSION_FAILED",
        );
      const payload = response.data.extensionOperation;
      return typeof payload === "string" ? JSON.parse(payload) : payload;
    } catch (error) {
      span.setStatus({ code: SpanStatusCode.ERROR });
      throw error;
    } finally {
      controllers.delete(controller);
      span.end();
    }
  }
  return { operation, cancel };
}

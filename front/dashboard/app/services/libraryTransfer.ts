import { uniqueDestination, type Destination } from "./ingestion.ts";
import { transferTicket, uploadFailure } from "./uploadTransport.ts";
import { UploadError, type UploadPlan } from "./upload.ts";
import {
  pengoloMutation,
  PengoloRefusal,
  type FileRecord,
} from "~/utils/pengolo-api";

const uploadRefusal = (error: unknown): never => {
  if (error instanceof PengoloRefusal) throw uploadFailure(error.codes);
  throw error;
};

export const documentTarget = (
  destinations: Destination[],
  projectId: string | null,
  temporary: boolean,
  privateProject: boolean,
  attachment: boolean,
) => {
  if (projectId && temporary) throw new UploadError("contract");
  const scope = temporary ? "temporary" : projectId ? "project" : "library";
  const target = uniqueDestination(
    destinations.filter((item) => item.scope === scope),
  );
  if (target.metadata.length) throw new UploadError("contract");
  const formats = target.formats.flatMap((format) => {
    const pdf = format.mime === "application/pdf";
    const text = format.mime === "text/plain" || format.mime === "text/csv";
    if (privateProject && !text && !pdf) return [];
    const cap =
      text && (privateProject || attachment)
        ? 65536
        : privateProject
          ? 16777216
          : format.maxBytes;
    return [{ ...format, maxBytes: Math.min(format.maxBytes, cap) }];
  });
  if (!formats.length) throw new UploadError("contract");
  return { ...target, formats };
};

interface LibraryContext {
  owner: string;
  projectId: string | null;
  temporarySession: string | null;
  onReady: (file: FileRecord) => void;
}

export const libraryTransfer = (
  target: Destination,
  context: LibraryContext,
): UploadPlan => {
  const { owner, projectId, temporarySession } = context;
  const validate = (file: FileRecord) => {
    if (
      !/^[a-f0-9]{32}$/.test(file.id) ||
      file.ownerId !== owner ||
      file.projectId !== projectId ||
      file.data.temporarySession !== temporarySession
    )
      throw new UploadError("contract");
  };
  return {
    destination: target.destination,
    formats: target.formats,
    ephemeral: !!temporarySession,
    reserve: async (input, signal) => {
      const result = await pengoloMutation<{
        file: FileRecord;
        url: string;
        headers: Array<{ name: string; value: string }>;
      }>(
        "beginPengoloUpload",
        { ...input, projectId, temporarySession },
        signal,
      ).catch(uploadRefusal);
      signal.throwIfAborted();
      validate(result.file);
      if (
        result.file.data.size !== input.size ||
        result.file.data.mime !== input.mime
      )
        throw new UploadError("contract");
      if (result.file.data.status === "ready") {
        return {
          admitted: true,
          id: result.file.id,
          notify: () => context.onReady(result.file),
        };
      }
      if (result.file.data.status !== "uploading")
        throw new UploadError("contract");
      return transferTicket(
        result.file.id,
        result.url,
        result.headers,
        input,
        "library",
      );
    },
    admit: async (id, signal) => {
      const ready = await pengoloMutation<FileRecord>(
        "finishPengoloUpload",
        { id, temporarySession },
        signal,
      ).catch(uploadRefusal);
      signal.throwIfAborted();
      validate(ready);
      if (ready.id !== id || ready.data.status !== "ready")
        throw new UploadError("rejected");
      return { id, notify: () => context.onReady(ready) };
    },
    discard: async (id) => {
      await pengoloMutation("deletePengoloFile", { id, temporarySession });
    },
  };
};

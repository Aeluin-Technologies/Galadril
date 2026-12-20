import { record, text } from "../shared/records.ts";

/** Parse interception payloads before fixture handlers read query variables. */
export function graphQL(value: unknown): {
  query: string;
  variables: Record<string, unknown>;
} {
  const request = record(value);
  const query = text(request.query);
  const { variables } = request;
  if (variables === undefined || variables === null)
    return { query, variables: {} };
  if (typeof variables !== "object" || Array.isArray(variables))
    throw new Error("Expected an object for GraphQL fixture variables");

  return { query, variables: record(variables) };
}

/** Gateway binds the exact media type, immutable write and byte digest before issuing a PUT. */
export const stagingHeaders = (value: unknown) => {
  const declaration = record(value);
  return [
    { name: "if-none-match", value: "*" },
    { name: "content-type", value: text(declaration.mime) },
    { name: "x-amz-checksum-sha256", value: text(declaration.checksum) },
  ];
};

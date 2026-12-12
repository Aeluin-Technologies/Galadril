/** Match a descriptor path without treating it as a regular expression. */
export function extensionRoute(
  pattern: string | undefined,
  path: string,
): boolean {
  if (!pattern) return false;
  const segments = path.split("/");
  const parts = pattern.split("/");
  return (
    segments.length === parts.length &&
    parts.every((segment, index) => {
      const value = segments[index];
      if (segment.startsWith(":"))
        return !!value && /^[A-Za-z0-9_-]{1,128}$/.test(value);
      return value === segment;
    })
  );
}

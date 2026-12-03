/** Protocol fields must reject control bytes without allocating a character array. */
export const hasAsciiControl = (
  value: string,
  includeDelete = true,
): boolean => {
  for (let index = 0; index < value.length; index++) {
    const code = value.charCodeAt(index);
    if (code < 32 || (includeDelete && code === 127)) return true;
  }
  return false;
};

/** Replaces path separators and C0 controls before inclusion in an archive. */
export const archiveFilename = (value: string): string => {
  let start = 0;
  let output = "";
  for (let index = 0; index < value.length; index++) {
    const code = value.charCodeAt(index);
    if (code < 32 || code === 47 || code === 92) {
      output += value.slice(start, index) + "_";
      start = index + 1;
    }
  }
  return start === 0 ? value : output + value.slice(start);
};

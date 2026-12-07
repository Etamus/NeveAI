export const MAX_BYTES = 4 * 1024 * 1024;
export function checkSource(text) {
  if (typeof text !== 'string' || !text.trim() || text.length > MAX_BYTES || Buffer.byteLength(text) > MAX_BYTES ||
      !text.isWellFormed() || /[\x00-\x08\x0e-\x1f\x7f]/.test(text))
    throw Error('Expected an existing nonempty text document of at most 4 MiB of UTF-8.');
}

// Every replacement is resolved against the same immutable original.
export function exactSpan(source,before,after,range) {
  if (!before || before.length>8192 || after.length>16384) throw Error('Use smaller, nonempty search blocks.');
  if (!source.includes(before) && source.includes('\r\n')) before=before.replace(/\r?\n/g,'\r\n');
  if (source.includes('\r\n') && !/(?<!\r)\n/.test(source)) after=after.replace(/\r?\n/g,'\r\n');
  const i=source.indexOf(before);
  if (i<0 || source.indexOf(before,i+1)>=0) throw Error('Excerpt missing or ambiguous. Include unique context.');
  const ranges=range ? (Array.isArray(range)?range:[range]) : null;
  if (ranges && !ranges.some(r=>r.start<=i && i+before.length<=r.end)) throw Error('Edit outside the selected excerpt.');
  if (before===after) throw Error('Replacement is unchanged.');
  return {at:i,before,after};
}

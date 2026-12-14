export const MAX_BYTES = 4 * 1024 * 1024;
export function checkSource(text) {
  if (typeof text !== 'string' || !text.trim() || text.length > MAX_BYTES || Buffer.byteLength(text) > MAX_BYTES ||
      !text.isWellFormed() || /[\x00-\x08\x0e-\x1f\x7f]/.test(text))
    throw Error('Expected an existing nonempty text document of at most 4 MiB of UTF-8.');
}

// Every replacement is resolved against the same immutable original.
export function exactSpan(source,before,after,line,{allowUnchanged=false}={}) {
  if (!before || before.length>8192 || after.length>16384) throw Error('Use smaller, nonempty search blocks.');
  if (!source.includes(before) && source.includes('\r\n')) before=before.replace(/\r?\n/g,'\r\n');
  if (source.includes('\r\n') && !/(?<!\r)\n/.test(source)) after=after.replace(/\r?\n/g,'\r\n');
  let i=source.indexOf(before);
  if(i<0) throw Error('Excerpt missing. Read the current source and copy it exactly.');
  if(line!==undefined && (!Number.isSafeInteger(line) || line<1)) throw Error('Invalid source line.');
  if(line!==undefined || source.indexOf(before,i+1)>=0) {
    let matches=0, exact=-1, newline=source.indexOf('\n'), row=1;
    const candidates=[];
    for(;i>=0;i=source.indexOf(before,i+1)) {
      while(newline>=0 && newline<i) { row++; newline=source.indexOf('\n',newline+1); }
      if(candidates.length<6) candidates.push(row);
      if(row===line) { exact=i; matches++; }
      if(matches>1 || line!==undefined && row>line || line===undefined && candidates.length===6) break;
    }
    if(matches!==1) throw Error('Excerpt missing or ambiguous. Matching lines: '+candidates.join(', ')+'. Supply unique context or the exact starting line.');
    i=exact;
  }
  if (before===after && !allowUnchanged) throw Error('Replacement is unchanged.');
  return {at:i,before,after};
}

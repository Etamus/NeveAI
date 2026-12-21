// Read only Playwright's event stream, never extract the archive or include
// page sources, DOM snapshots, input values or network bodies in the prompt.
export async function failureTimeline(path) {
  const {yauzl}=await import('playwright-core/lib/zipBundle');
  return new Promise((resolve,reject)=>yauzl.open(path,{lazyEntries:true},(err,zip)=>{
    if(err) return reject(err);
    const finish=events=>{zip.close();resolve(events);};
    zip.on('error',reject);
    zip.on('end',()=>resolve([]));
    zip.on('entry',entry=>{
      if(entry.fileName!=='trace.trace') return zip.readEntry();
      if(entry.uncompressedSize>8*1024*1024) return finish([]);
      zip.openReadStream(entry,(error,stream)=>{
        if(error) return reject(error);
        const chunks=[];
        stream.on('error',reject);
        stream.on('data',chunk=>chunks.push(chunk));
        stream.on('end',()=>{
          const events=[], calls=new Map();
          for(const line of Buffer.concat(chunks).toString().split('\n')) {
            if(!line) continue;
            let e;
            try { e=JSON.parse(line); } catch { continue; }
            if(e.type==='before' && /^(click|press|fill|selectOption|waitForSelector|keyboard\w+|mouse\w+)$/.test(e.method))
              calls.set(e.callId,{method:e.method,selector:e.params?.selector?.slice(0,160),start:e.startTime});
            const call=calls.get(e.callId);
            if(!call) continue;
            if(e.type==='after') {
              const {start,...info}=call;
              events.push({...info,ms:Math.round(e.endTime-start),failed:!!e.error});
              calls.delete(e.callId);
            }
          }
          finish(events.slice(-6));
        });
      });
    });
    zip.readEntry();
  }));
}

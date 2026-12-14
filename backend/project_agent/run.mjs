import { portuguese, visibleReason } from './worker-status.mjs';

const controller = new AbortController();
const send = frame => process.stdout.write(JSON.stringify(frame) + '\n');
let pt=false;
const empty = reason => ({ok:false,reason:visibleReason(reason,pt)});
let active = false, finished = false, pending, id = 0;
let chunks = [], size = 0;
let taskDeadline;
const startup = setTimeout(() => stop('Timed out waiting for start.'), 60000);
function finish(result) {
  if (finished) return;
  finished = true;
  clearTimeout(startup);
  clearTimeout(taskDeadline);
  send({type:'result', ...result});
  process.stdin.destroy();
}
function stop(reason) {
  if (finished) return;
  controller.abort(Error(reason));
  if (!active) finish(empty(reason));
}
function request(body, signal) {
  signal.throwIfAborted();
  return new Promise((resolve,reject) => {
    const current = ++id;
    const settle = (err,value) => {
      signal.removeEventListener('abort',abort);
      pending = undefined;
      if (err) reject(err); else resolve(value);
    };
    const abort = () => settle(signal.reason ?? Error('Task cancelled.'));
    signal.addEventListener('abort',abort,{once:true});
    pending = {id:current,settle};
    send({type:'inference',id:current,body});
  });
}
function frame(line) {
  if (finished || controller.signal.aborted) return;
  let m;
  try { m = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(line)); }
  catch { return stop('Malformed NDJSON from parent.'); }
  if (!active && m?.type === 'start') {
    active = true;
    pt=portuguese(m);
    clearTimeout(startup);
    // The parent observes streamed token progress. Bound the entire task here, not each completion.
    taskDeadline = setTimeout(() => stop('Task exceeded the 45-minute deadline.'), 45*60*1000);
    const browserCheck=async (html,options)=>{
      const {runBrowserCheck}=await import('./browser-check.mjs');
      const {offlinePreview}=await import('./offline-preview.mjs');
      const preview=offlinePreview(html,{...options,strictPreviewScripts:true,optionalOfflineFonts:m.workbench===true});
      return runBrowserCheck(preview.html,preview.options);
    };
    const execute = async () => {
      const {runWorkbench} = await import('./pi-workbench.mjs');
      return runWorkbench(m,{request,browserCheck,step:(text,screenshot) => send({type:'step',text,screenshot}),signal:controller.signal});
    };
    execute()
      .then(result=>finish(controller.signal.aborted ? empty(controller.signal.reason.message) : result),
        () => finish(empty('Document correction failed.')));
  } else if (active && m?.type === 'cancel') stop('Task cancelled by parent.');
  else if (m?.type === 'completion' && pending && m.id === pending.id) {
    pending.settle(m.error || !m.body ? Error(typeof m.error === 'string' && m.error ? m.error.slice(0,240) : 'Parent inference failed.') : null,m.body);
  } else stop('Unexpected message type or inference ID.');
}
process.stdin.on('data', chunk => {
  let from = 0;
  while (from < chunk.length && !finished && !controller.signal.aborted) {
    const lf = chunk.indexOf(10,from), part = chunk.subarray(from, lf < 0 ? chunk.length : lf);
    size += part.length;
    if (size > 32 * 1024 * 1024) return stop('NDJSON frame limit exceeded.');
    chunks.push(part);
    if (lf < 0) return;
    frame(Buffer.concat(chunks,size));
    chunks = []; size = 0; from = lf + 1;
  }
});
process.stdin.on('end', () => stop('Parent closed input.'));
process.stdin.on('error', () => stop('Parent input failed.'));
process.stdout.on('error', () => { controller.abort(); process.exit(1); });

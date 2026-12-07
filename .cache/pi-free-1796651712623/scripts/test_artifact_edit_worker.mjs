// Offline ship fixture. Use the release Node, the installed package and synthetic
// NDJSON completions. Neither the fixture source nor any model output is executed.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const pkg = process.argv[2] ?? fileURLToPath(new URL('../backend/project_agent/', import.meta.url));
const source = '{\n  "title": Draft,\n  "unchanged": true\n}\n';
const start = {type:'start', model:'fixture', lang:'en', diagnostic:'SyntaxError: Unexpected token D in JSON',
  filename:'note.json', language:'json', source, contextWindow:32768, maxTokens:65536};
async function replay(frame, expectEdit) {
  const child = spawn(process.execPath, ['--no-global-search-paths', resolve(pkg,'run.mjs')], {
    cwd:pkg, windowsHide:true, stdio:['pipe','pipe','inherit']
  });
  const closed = once(child,'close');
  const timer = setTimeout(()=>child.kill(), 20000);
  let result, calls = 0;
  try {
    const send = msg => child.stdin.write(JSON.stringify(msg)+'\n');
    const lines = createInterface({input:child.stdout});
    send(frame);
    for await (const line of lines) {
      const event = JSON.parse(line);
      if (event.type==='step') continue;
      if (event.type==='result') {
        assert.equal(result,undefined);
        result=event;
        child.stdin.end();
        continue;
      }
      assert.equal(event.type,'inference');
      assert.ok(expectEdit && ++calls<=2, 'Unexpected inference request');
      assert.equal(event.body.tools,undefined);
      const packet=JSON.parse(event.body.messages[1].content);
      assert.equal(packet.error,start.diagnostic);
      send({type:'completion',id:event.id,body:{usage:{total_tokens:100},choices:[{
        finish_reason:'stop',message:{content:JSON.stringify(packet.passages ? {fixed:true,before:': Draft',after:': "Draft"'} : {edits:[['Draft','"Draft"']]})}
      }]}});
    }
    assert.equal((await closed)[0],0);
    assert.equal(result?.ok,expectEdit,JSON.stringify(result));
    if (expectEdit) {
      assert.ok(calls>0);
      assert.equal(result.source,source.replace('Draft','"Draft"'));
    } else assert.equal(result.source,undefined);
  } finally {clearTimeout(timer);child.kill();await closed;}
}
const missingSource={...start};
delete missingSource.source;
await replay(missingSource,false);
await replay(start,true);
console.log('PASS: missing source refused before inference; exact edit returned as corrected JSON.');

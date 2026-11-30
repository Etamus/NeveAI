// Opt-in live test: start with the requested GGUF unloaded and an idle backend.
import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

const base = 'http://127.0.0.1:8080';
const profile = JSON.parse(process.env.TEST_CHAT_LOAD_PROFILE);
const id = 'local/' + profile.filename.replace(/\.gguf$/i, '');
assert.deepEqual((await (await fetch(base+'/api/tasks')).json()).tasks, []);
assert.deepEqual((await (await fetch(base+'/llamacpp/models/loaded')).json()).models, []);
const browser = await chromium.launch();
try {
    const page = await browser.newPage();
    const api = async (path, data) => {
        const response = data ? await page.request.post(base + path,{data}) : await page.request.get(base + path);
        assert.ok(response.ok(), path + ': ' + response.status());
        return response.json();
    };
    await page.addInitScript(() => {
        window.loadPhases = [];
        window.addEventListener('neveai:local-model-runtime', e => {
            window.loadPhases.push(e.detail.phase);
            if (e.detail.phase === 'start') window.draftAtLoad = {
                ongoing: !!document.querySelector('[data-composer-root][data-ongoing="true"]'),
                draft: document.querySelector('#chat-input')?.textContent
            };
        });
    });
    let preparations = 0, completions = 0;
    await page.route('**/api/chat/prepare-local', r => {
        preparations++;
        if (preparations === 1) return r.fulfill({status:400,json:{detail:'Test load failure'}});
        return r.continue({postData:JSON.stringify({model:id,local_load_profile:profile})});
    });
    await page.route('**/api/chat/completions', r => {
        completions++;
        const body = r.request().postDataJSON();
        assert.equal(body.model, id);
        assert.ok(body.chat_id.startsWith('local:'), 'Use only a temporary chat');
        assert.ok(body.local_load_profile);
        return r.continue({postData: JSON.stringify({...body, local_load_profile:profile,
            params:{...body.params,max_tokens:64,reasoning_mode:'quick',no_think:true}})});
    });
    await page.goto(base+'/?temporary-chat=true&model='+encodeURIComponent(id));
    const toast = page.locator('[data-neve-toast-kind="runtime"]');
    await page.locator('#chat-input').fill('Rascunho preservado');
    await page.locator('#send-message-button').click();
    await page.getByText('Test load failure',{exact:true}).first().waitFor();
    assert.equal(completions,0);
    assert.equal(await page.locator('#chat-input').innerText(),'Rascunho preservado');
    for (const turn of [1,2]) {
        await page.locator('#chat-input').fill('Responda apenas OK.');
        await page.locator('#send-message-button').click();
        if (turn === 1) {
            await toast.locator('text=/Carregando modelo|Loading model/i').waitFor({timeout:30000});
            await page.waitForFunction(()=>window.loadPhases.includes('success'), null, {timeout:120000});
            assert.deepEqual(await page.evaluate(()=>window.draftAtLoad),{ongoing:false,draft:'Responda apenas OK.'});
        }
        await page.waitForFunction(n=>Array.from(document.querySelectorAll('.chat-assistant')).filter(e=>e.textContent.includes('OK')).length>=n,turn,{timeout:90000});
        await page.waitForFunction(async()=>!(await (await fetch('/api/tasks')).json()).tasks.length);
        assert.deepEqual(await page.evaluate(()=>window.loadPhases), ['start','success']);
        console.log(turn === 1 ? 'PASS: visible loading toast and completed cold response' : 'PASS: warm response without another loading toast');
        if (turn === 1 && process.env.TEST_CANCEL_VIDEO === '1') {
            const before = (await api('/llamacpp/models/loaded')).models[0];
            const temp = 'local:test-cancel-' + crypto.randomUUID();
            const {task_id} = await api('/api/chat/completions',{
                model:'neve-media/video_generation', features:{video_generation:true},
                messages:[{role:'user',content:'A blue cube.'}], stream:true,
                id:'test-video',chat_id:temp,session_id:temp
            });
            assert.ok(task_id);
            try {
                await page.waitForFunction(async()=>!(await (await fetch('/llamacpp/models/loaded')).json()).models.length,
                    null,{timeout:60000,polling:100});
            } finally {
                await api('/api/tasks/stop/'+task_id,{});
            }
            const after = (await api('/llamacpp/models/loaded')).models[0];
            for (const key of Object.keys(profile).concat('id','context_auto')) assert.equal(after[key],before[key],key);
            console.log('PASS: stopped video during standby; preceding LLM restored before next turn');
        }
    }
    assert.equal(preparations,2, 'Existing chat must not repeat new-chat preflight');
    assert.equal(completions,2);
} finally { await browser.close(); }

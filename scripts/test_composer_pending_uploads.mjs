import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

import { createServer } from 'node:http';
import sirv from 'sirv';

const server = createServer(sirv('backend/neveai/frontend', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
  browser = await chromium.launch({ executablePath: process.env.NEVE_TEST_BROWSER });
  for (const width of [1366, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 800 }, locale: width === 1366 ? 'pt-BR' : 'en-US' });
    await installMobileOfflineApi(page);
    await page.addInitScript(() => {
      const fetchOriginal = window.fetch.bind(window);
      window.preparations = {};
      window.fetch = (...args) => {
        const match = String(args[0]).match(/files\/(upload-[012])\/process\/status/);
        if (!match) return fetchOriginal(...args);
        return Promise.resolve(new Response(new ReadableStream({
          start(controller) { window.preparations[match[1]] = controller; }
        }), {headers:{'Content-Type':'text/event-stream'}}));
      };
    });
    const uploads = [];
    let submissions = 0;
    await page.route('**/api/chat/completions', route => {
      submissions++;
      return route.fulfill({ status: 400, json: {} });
    });
    await page.route('**/api/v1/files/?**', route => {
      if (route.request().method() !== 'POST') return route.fallback();
      uploads.push(route);
    });
    await page.route('**/api/v1/files/*/process/status**', route =>
      route.fulfill({ contentType: 'text/event-stream', body: 'data: [DONE]\n' }));
    await page.goto(process.env.NEVE_TEST_URL || `http://127.0.0.1:${server.address().port}`);
    const input = page.locator('#chat-input:visible');
    await input.waitFor();
    const suggestions = page.locator('[data-new-chat-suggestions]');
    const menu = page.locator('.composer-integrations-menu');
    const openMenu = () => page.locator('.composer-more-trigger:visible').click();
    const documents = menu.locator('[data-file-generation-option]');
    const chip = page.locator('[data-file-generation-chip]:visible');
    await suggestions.waitFor();
    await input.fill('a');
    await suggestions.waitFor({ state: 'hidden' });
    await input.fill('');
    await suggestions.waitFor();
    await openMenu();
    await documents.click();
    await chip.waitFor();
    await suggestions.waitFor({ state: 'hidden' });
    await openMenu();
    const search = menu.getByRole('button', { name: /Busca na web|Web search|Search the web/i }).first();
    await search.click();
    await chip.waitFor({ state: 'hidden' });
    await openMenu();
    assert.equal(await search.getAttribute('aria-pressed'), 'true');
    assert.equal(await documents.getAttribute('aria-pressed'), 'false');
    await documents.click();
    await openMenu();
    assert.equal(await search.getAttribute('aria-pressed'), 'false');
    assert.equal(await documents.getAttribute('aria-pressed'), 'true');
    await page.keyboard.press('Escape');
    await chip.click();
    await suggestions.waitFor();
    console.log('PASS suggestions and exclusive document tools:', width);
    await page.locator('input[type=file][multiple][hidden]').first().setInputFiles(
      ['first.txt', 'second.txt'].map(name => ({ name, mimeType: 'text/plain', buffer: Buffer.from(name) })));
    await page.waitForFunction(() => document.body.textContent.includes('second.txt'));
    await suggestions.waitFor({state:'hidden'});
    await input.fill('Please read the attachments.');
    const send = page.locator('#send-message-button:visible');
    const checkPending = async () => {
      assert(await send.isDisabled(), 'Send must be disabled with a pending upload');
      assert(await send.evaluate(el => el.classList.contains('bg-gray-200')), 'Pending upload has enabled colors');
    };
    await checkPending();
    await input.press('Enter');
    assert.equal(submissions, 0);
    const deadline = Date.now() + 10000;
    while (uploads.length < 2 && Date.now() < deadline) await page.waitForTimeout(40);
    assert.equal(uploads.length, 2);
    const first = page.locator('.composer-file-tile').filter({ hasText: 'first.txt' });
    const firstIcon = first.locator('button[aria-busy] > span:first-child svg');
    assert.equal(await firstIcon.count(), 0);
    assert.equal(await page.locator('.composer-file-tile .orbiting-spheres').count(), 0);
    await first.hover();
    const tip = page.getByRole('tooltip').filter({hasText:/^(Enviando\.\.\.|Uploading\.\.\.|\d*%)$/});
    await tip.filter({hasText:/Enviando\.\.\.|Uploading\.\.\./}).waitFor();
    const stage = (id, data) => page.evaluate(({id, data}) => {
      const stream = window.preparations[id];
      stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify(data)+'\n\n'));
      if (data.status==='completed' || data.status==='failed') stream.close();
    }, {id,data});
    const finish = (index) => uploads[index].fulfill({
      json: { id: 'upload-' + index, filename: index + '.txt', meta: { content_type: 'text/plain' } }
    });
    await finish(0);
    await page.waitForFunction(()=>window.preparations['upload-0']);
    await stage('upload-0',{status:'pending',progress:50});
    await tip.filter({hasText:/^50%$/}).waitFor();
    assert.equal(await firstIcon.count(), 0);
    await stage('upload-0',{status:'pending',progress:100});
    await tip.waitFor({state:'hidden'});
    assert.equal(await firstIcon.count(), 0);
    await stage('upload-0',{status:'completed'});
    await firstIcon.waitFor();
    await checkPending();
    await finish(1);
    await page.waitForFunction(()=>window.preparations['upload-1']);
    await stage('upload-1',{status:'completed'});
    await page.waitForFunction(() => Array.from(document.querySelectorAll('#send-message-button')).some(el => el.offsetWidth && !el.disabled));
    assert(!await send.evaluate(el => el.classList.contains('bg-gray-200')));
    console.log('PASS pending -> one ready -> both ready:', width);
    await input.fill('');
    await suggestions.waitFor({state:'hidden'});
    for (const name of ['first.txt', 'second.txt']) {
      const tile = page.locator('.composer-file-tile').filter({hasText:name});
      await tile.hover();
      await tile.getByRole('button', {name:/Remove file|Remover arquivo/i}).click();
      await tile.waitFor({state:'detached'});
      await suggestions.waitFor({state:name === 'first.txt' ? 'hidden' : 'visible'});
    }
    await page.locator('input[type=file][multiple][hidden]').first().setInputFiles({
      name:'blocked.avi', mimeType:'video/avi', buffer:Buffer.from('fixture')
    });
    await page.waitForFunction(()=>document.body.textContent.includes('blocked.avi'));
    const until = Date.now()+5000;
    while (uploads.length<3 && Date.now()<until) await page.waitForTimeout(30);
    await finish(2);
    await page.waitForFunction(()=>window.preparations['upload-2']);
    await stage('upload-2',{status:'failed',error:'File type video/avi is not supported for processing'});
    const message = width===1366 ? 'O tipo de arquivo video/avi não é compatível com o processamento'
      : 'File type video/avi is not supported for processing';
    await page.getByText(message,{exact:true}).first().waitFor();
    console.log('PASS localized attachment error without prefix:',width);
    if (width===1366) {
      await page.locator('#temporary-chat-button:visible').click();
      await page.evaluate(() => {
        const read = FileReader.prototype.readAsText;
        FileReader.prototype.readAsText = function(file,...args) {
          if (file.name !== 'local-progress.txt') return read.call(this,file,...args);
          window.advanceLocalRead = () => this.dispatchEvent(new ProgressEvent('progress',{
            lengthComputable:true,loaded:43,total:100
          }));
          window.finishLocalRead = () => read.call(this,file,...args);
        };
      });
      await page.locator('input[type=file][multiple][hidden]').first().setInputFiles({
        name:'local-progress.txt',mimeType:'text/plain',buffer:Buffer.from('local text')
      });
      await page.locator('.composer-file-tile').filter({hasText:'local-progress.txt'}).hover();
      await page.evaluate(()=>window.advanceLocalRead());
      await tip.filter({hasText:/^43%$/}).waitFor();
      await page.evaluate(()=>window.finishLocalRead());
      await tip.waitFor({state:'hidden'});
      assert.equal(uploads.length,3);
      console.log('PASS temporary chat: local read progress without uploading');
    }
    await page.close();
  }
} finally {
  await browser?.close();
  server.close();
}

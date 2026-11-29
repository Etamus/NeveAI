import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

let browser;
try {
  browser = await chromium.launch({ executablePath: process.env.NEVE_TEST_BROWSER });
  for (const width of [1366, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 800 } });
    await installMobileOfflineApi(page);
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
    await page.goto(process.env.NEVE_TEST_URL || 'http://127.0.0.1:8080');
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
    const finish = (index) => uploads[index].fulfill({
      json: { id: 'upload-' + index, filename: index + '.txt', meta: { content_type: 'text/plain' } }
    });
    const processed = page.waitForResponse(r => r.url().includes('upload-0/process/status'));
    await finish(0);
    await processed;
    await checkPending();
    await finish(1);
    await page.waitForFunction(() => Array.from(document.querySelectorAll('#send-message-button')).some(el => el.offsetWidth && !el.disabled));
    assert(!await send.evaluate(el => el.classList.contains('bg-gray-200')));
    console.log('PASS pending -> one ready -> both ready:', width);
    await page.close();
  }
} finally {
  await browser?.close();
}

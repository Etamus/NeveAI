import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { existsSync } from 'node:fs';
import { chromium } from '../backend/project_agent/node_modules/playwright-core/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';
import sirv from 'sirv';

const server=createServer(sirv('build',{single:true}));
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const base='http://127.0.0.1:'+server.address().port;
let browser;
try {
	const edge=process.env.TEST_BROWSER ?? [
		'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
		'C:/Program Files/Google/Chrome/Application/chrome.exe',
		'C:/Program Files/BraveSoftware/Brave-Browser/Application/brave.exe'
	].find(existsSync);
	browser=await chromium.launch({executablePath:edge});
	const page=await browser.newPage({locale:'pt-BR',viewport:{width:1150,height:720}});
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	await page.goto(base);
	const more=page.locator('.composer-more-trigger').first();
	await more.click();
	await page.locator('[data-file-generation-option]').waitFor();
	assert.equal(await page.locator('[data-program-option]').count(),0);
	await page.keyboard.press('Escape');
	const model=page.locator('button[id^="model-selector-"][id$="-button"]').first();
	async function preferences() {
		await model.click();
		await page.getByRole('button',{name:'Predefinições',exact:true}).click();
		return page.getByRole('switch',{name:'Agente de programação'});
	}
	const toggle=await preferences();
	assert.equal(await toggle.getAttribute('aria-checked'),'false');
	await toggle.click();
	await page.waitForFunction(()=>localStorage.getItem('neveai.code-workbench')==='true');
	await page.screenshot({path:'logs/code-workbench-predefinicoes.png',animations:'disabled'});
	await page.mouse.click(1080,180);
	await toggle.waitFor({state:'detached'});
	await more.click();
	await page.locator('[data-file-generation-option]').waitFor();
	assert.equal(await page.locator('[data-program-option],[data-program-chip]').count(),0);
	await page.reload();
	assert.equal(await page.evaluate(()=>localStorage.getItem('neveai.code-workbench')),'true');
	await more.click();
	await page.locator('[data-file-generation-option]').waitFor();
	assert.equal(await page.locator('[data-program-option]').count(),0);
	await page.keyboard.press('Escape');
	await (await preferences()).click();
	await page.waitForFunction(()=>localStorage.getItem('neveai.code-workbench')==='false');
	await page.mouse.click(1080,180);
	await more.click();
	await page.locator('[data-file-generation-option]').waitFor();
	assert.equal(await page.locator('[data-program-option]').count(),0);
	const id='agent-qa';
	const code='<!doctype html><html><body><button id="fail">Run</button><script>document.querySelector("#fail").onclick=()=>{throw Error("QA preview failure")}</script></body></html>';
	const history={currentId:'a',messages:{
		u:{role:'user',id:'u',content:'Make a web artifact',parentId:null,childrenIds:['a']},
		a:{role:'assistant',id:'a',content:'\x60\x60\x60html\n'+code+'\n\x60\x60\x60',parentId:'u',childrenIds:[],done:true,model:'local/mobile-fixture'}
	}};
	await page.route('**/api/v1/chats/'+id,route=>route.fulfill({json:{id,chat:{history,models:['local/mobile-fixture']}}}));
	const open=page.locator('[data-artifact-open]').first();
	const preview=page.locator('[data-artifact-preview]');
	const repair=preview.getByRole('button',{name:/^Enviar erro$/});
	async function showFailure() {
		await page.goto(base+'/c/'+id);
		await open.click();
		await preview.frameLocator('iframe').locator('#fail').click();
		await preview.getByRole('status').getByText(/QA preview failure/).waitFor();
		assert.equal(await page.locator('[data-artifact-edit],[data-artifact-edit-target]').count(),0);
	}
	await showFailure();
	assert.equal(await repair.count(),0,'Repair button must be absent when off');
	await page.evaluate(()=>localStorage.setItem('neveai.code-workbench','true'));
	await showFailure();
	await repair.waitFor();
	console.log('PASS: opt-in, persistence, opt-out, and no manual programming entry or chip.');
} finally {
	await browser?.close();
	await new Promise(resolve=>server.close(resolve));
}

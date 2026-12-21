import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {chromium} from 'playwright';
import sirv from 'sirv';
import {installMobileOfflineApi} from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv(process.env.NEVE_BUILD_DIR || 'build', {single:true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
	const page = await browser.newPage({viewport:{width:1280,height:800}, locale:'pt-BR'});
	page.setDefaultTimeout(5000);
	await installMobileOfflineApi(page);
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.7.52',
		features:{auth:false, enable_websocket:false, enable_version_update_check:true},file:{max_file_count:10}}}));
	await page.addInitScript(() => localStorage.setItem('token','fixture'));
	const url = 'http://127.0.0.1:'+server.address().port;
	let neve = true;
	await page.route('**/api/version/updates', r => r.fulfill({json:{
		current_tag:'v3.7.52', latest_tag:'v3.7.84', neve_update_available:neve, update_available:true,
		release_notes:'## Novidades\n- Corrigi a instalação e inicialização do aplicativo.',
		llama_cpp:{current_tag:'b1',latest_tag:'b13468',update_available:true,release_notes:'<details open>\n\njinja : fix dictsort'}
	}}));
	const rows = ['Zulu','Bravo','Alpha'].map((name,i)=>({name,id:name,repo:'NeveAI/'+name,size_label:[2,4,1][i]+' GB'}));
	await page.route('**/llamacpp/catalog',r=>r.fulfill({json:{models:[...rows].reverse()}}));
	let statsCalls=0;
	await page.route('**/llamacpp/huggingface/curated-stats',r=>{
		statsCalls++;
		return r.fulfill({json:Object.fromEntries(
			rows.map((m,i)=>[m.repo,{created:'202'+i+'-01-01',downloads:100-i}]))});
	});
	await page.route('**/llamacpp/huggingface/search?**', r=>{
		const sort = new URL(r.request().url()).searchParams.get('sort');
		const models = rows.map((m,i)=>({id:'Other/'+m.name,size:[20,40,10][i],downloads:100-i,likes:0}));
		if (sort==='recent') models.reverse();
		return r.fulfill({json:{models,next_cursor:null}});
	});
	await page.route('**/llamacpp/huggingface/files?**',r=>r.fulfill({json:{models:[],encoders:[]}}));
	const toast = page.locator('[data-neve-toast-kind=update]');
	for (neve of [true,false]) {
		await page.goto(url);
		const text = await toast.innerText();
		assert.match(text,neve ? /v3\.7\.84\s+Corrigi/ : /b13468\s+jinja/);
		assert.doesNotMatch(text,/Detalhes|e mais/);
		assert.notEqual(await toast.getByText(neve?'v3.7.84':'b13468',{exact:true}).evaluate(el=>getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
		const buttons = await toast.locator('button').evaluateAll(els=>els.map(el=>el.getBoundingClientRect()));
		assert.equal(buttons.length,2);
		assert.equal(buttons[0].y,buttons[1].y);
		assert(buttons[0].right <= buttons[1].x);
		if(process.env.NEVE_TOAST_SHOT && neve) await toast.locator(':scope > div').screenshot({path:process.env.NEVE_TOAST_SHOT});
		await toast.locator('button').first().click();
		await toast.waitFor({state:'hidden'});
	}
	await page.getByRole('button',{name:/^Modelos$/}).first().click();
	await page.getByRole('button',{name:/^Baixar modelos$/i}).click();
	const headings = page.locator('[data-catalog-section-heading]');
	const top=page.locator('[data-catalog-model]').first();
	for (const index of [0,1]) {
		await page.locator(index?'[data-hf-repo]':'[data-catalog-model]').first().getByText(index?'Zulu':'Alpha',{exact:true}).waitFor();
		if (!index) assert.equal(statsCalls,0);
		await headings.nth(index).getByRole('button',{name:'Ordenar modelos'}).click();
		await page.locator('[aria-checked=true]').filter({hasText:'Mais baixados'}).waitFor();
		await page.getByText('Mais baixados',{exact:true}).filter({visible:true}).last().click();
		await top.getByText('Zulu',{exact:true}).waitFor();
		for(const [label,expected] of [['Nome','Alpha'],['Mais recentes','Alpha'],['Mais baixados','Zulu']]){
			await headings.nth(index).getByRole('button',{name:'Ordenar modelos'}).click();
			assert.equal(await page.getByText('Tamanho',{exact:true}).filter({visible:true}).count(),0);
			await page.getByText(label,{exact:true}).filter({visible:true}).last().click();
			const first = page.locator(index?'[data-hf-repo]':'[data-catalog-model]').first();
			await first.getByText(expected,{exact:true}).waitFor();
			if(index) assert.match(await page.locator('[data-catalog-model]').first().innerText(),/Zulu/);
		}
	}
	console.log('PASS: toast priority, release notes, aligned actions and six independent sorts');
	const previousCalls=statsCalls;
	await page.reload();
	await page.getByRole('button',{name:/^Modelos$/}).first().click();
	await page.getByRole('button',{name:/^Baixar modelos$/i}).click();
	await top.getByText('Alpha',{exact:true}).waitFor();
	assert.equal(statsCalls,previousCalls);
	console.log('PASS: initial catalog order preserved without fetching download counts');
	await page.route('**/files/artifact-sources',r=>r.fulfill({json:[
		{id:'edit:rev',chat_id:'office',edit_file_id:'rev',filename:'office.html',
			display_name:'Office revised',content_type:'text/html',created_at:2,updated_at:2},
		{id:'office-msg',chat_id:'office',created_at:1,updated_at:1}
	]}));
	await page.route('**/files/artifact-sources/office-msg',r=>r.fulfill({json:{
		content:'```html\n<html><title>Original</title><body>Before</body></html>\n```'
	}}));
	await page.route('**/files/generated**',r=>r.fulfill({json:[]}));
	await page.route('**/files/rev/content',r=>r.fulfill({contentType:'text/html',
		body:'<html><title>New</title><body>Revised content</body></html>'}));
	await page.goto(url+'/library');
	await page.locator('.library-item').filter({hasText:'Original'}).waitFor();
	await page.locator('.library-item').filter({hasText:'Office revised'}).click();
	await page.frameLocator('iframe').last().getByText('Revised content').waitFor();
	console.log('PASS: original and revised file in library, revised preview contents');
} finally {
	await browser?.close();
	server.close();
}

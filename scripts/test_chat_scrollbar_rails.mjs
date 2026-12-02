import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import utils from '../logs/ui-image-26/node_modules/playwright-core/lib/utilsBundle.js';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ ignoreDefaultArgs: ['--hide-scrollbars'] });
async function checkTitlePaint(page, list, dark) {
	const row = list.locator('[data-sidebar-chat-row]').filter({hasText:'Scroll test 20'});
	await row.evaluate(el=>el.scrollIntoView({block:'center'}));
	const rect = () => row.locator('.sidebar-entry-title').boundingBox();
	for (const dy of [93,-87]) {
		const before = await rect();
		await page.mouse.move(before.x+12,before.y+8);
		await page.mouse.wheel(0,dy);
		await page.waitForFunction(y=>Math.abs(document.querySelector('[href="/c/rail-20"] .sidebar-entry-title').getBoundingClientRect().y-y)>5,before.y);
		await page.mouse.move(800,450);
		const box = await rect();
		const clip = {x:Math.floor(box.x),y:Math.floor(box.y)-2,width:80,height:Math.ceil(box.height)+4};
		const ink = async () => {
			const p=utils.PNG.sync.read(await page.screenshot({clip}));
			const points=[];
			for(let y=0;y<p.height;y++) for(let x=0;x<p.width;x++){
				const v=p.data[4*(y*p.width+x)];
				if(dark ? v>160 : v<100) points.push([x,y]);
			}
			assert(points.length>20,'No title glyphs in screenshot');
			return points;
		};
		const a=await ink();
		const actionRects = () => row.locator('.sidebar-chat-actions button:visible').evaluateAll(buttons =>
			buttons.map(b=>b.getBoundingClientRect().toJSON()));
		const controls = await actionRects();
		assert(controls.length > 0);
		await page.mouse.move(box.x+32, box.y+box.height/2);
		await row.locator('.sidebar-chat-actions').waitFor();
		assert.deepEqual(await rect(),box,'Hover changed title layout');
		assert.deepEqual(await actionRects(), controls,'Hover shifted sidebar actions');
		const b=await ink();
		const set=new Set(b.map(([x,y])=>x+':'+y));
		let best=0,bestShift=[0,0];
		for(const dx of [0,-1,1,-2,2]) for(const dy of [0,-1,1,-2,2]) {
			const score=a.filter(([x,y])=>set.has((x+dx)+':'+(y+dy))).length;
			if(score>best){ best=score; bestShift=[dx,dy]; }
		}
		assert.deepEqual(bestShift,[0,0],'Hover moved painted title after wheel');
	}
}
async function checkBottomFade(page, list) {
	// Put the clipping edge through the middle of actual glyphs, not the row padding.
	const clip = await list.evaluate(el => {
		const title = el.querySelector('[href="/c/rail-59"] .sidebar-entry-title');
		const edge = el.getBoundingClientRect().bottom;
		const rect = title.getBoundingClientRect();
		el.scrollTop += rect.y + rect.height / 2 - edge;
		return {x: Math.ceil(rect.x), y: Math.floor(edge)-2, width: 80, height: 2};
	});
	const sample = async () => utils.PNG.sync.read(await page.screenshot({clip, scale:'css'})).data;
	const visible = await sample();
	const hide = await page.addStyleTag({content:'.sidebar-entry-title {visibility:hidden !important}'});
	const background = await sample();
	await hide.evaluate(el=>el.remove());
	const maxDiff = visible.reduce((max, v, i) => Math.max(max, Math.abs(v-background[i])), 0);
	assert(maxDiff <= 2, 'Title ink leaked at bottom of fade: '+maxDiff);
}
try {
	const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: Number(process.env.TEST_DPR || 1) });
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture';
	const chats = Array.from({ length: 60 }, (_, i) => ({ id: 'rail-' + i, title: 'Scroll test ' + i, updated_at: 1700000000 - i }));
	await page.route('**/api/v1/chats/?*', route => route.fulfill({ json: chats }));
	await page.route('**/api/v1/chats/rail-0', route => route.fulfill({ json: { id: 'rail-0', chat: { models: [model], history: {
		currentId: 'a', messages: {
			u: { id:'u', role:'user', parentId:null, childrenIds:['a'], content:'Test' },
			a: { id:'a', role:'assistant', model, parentId:'u', childrenIds:[], done:true, content: 'A long line of text.\n\n'.repeat(100) }
		}
	} } } }));
	await page.goto('http://127.0.0.1:' + server.address().port + '/c/rail-0');
	await page.locator('#message-a:visible').waitFor();
	const list = page.locator('.sidebar-scroll-fade');
	await list.getByText('Scroll test 59', { exact:true }).waitFor({state:'attached'});
	await page.addStyleTag({ content: '.sidebar-scroll-fade::-webkit-scrollbar-thumb, #messages-container::-webkit-scrollbar-thumb { background: rgb(237, 29, 190); border: none; }' });
	for (const dark of [true, false]) {
		await page.evaluate(dark => document.documentElement.classList.toggle('dark', dark), dark);
		await page.evaluate(scale=>document.documentElement.style.setProperty('--app-text-scale',scale),process.env.TEST_SCALE || '1.15');
		await checkTitlePaint(page,list,dark);
		await checkBottomFade(page,list);
		await page.locator('#sidebar-neveai-name').hover();
		const visibility = () => list.evaluate(el => getComputedStyle(el,'::-webkit-scrollbar-thumb').visibility);
		assert.equal(await visibility(), 'visible');
		for (const bottom of [false, true]) {
			await list.evaluate((el,bottom) => { el.scrollTop = bottom ? el.scrollHeight : 0; }, bottom);
			await page.waitForFunction(bottom => {
				const frame = document.querySelector('.sidebar-list-frame');
				return getComputedStyle(frame, '::before').opacity === (bottom ? '1' : '0')
					&& (parseFloat(getComputedStyle(frame, '::after').height) === 0) === bottom;
			},bottom);
			if (bottom) {
				const gap = await list.evaluate(el=>el.getBoundingClientRect().bottom -
					el.querySelector('[href="/c/rail-59"]').getBoundingClientRect().bottom);
				assert(gap >= 6, 'Last conversation touches bottom edge: ' + gap);
			}
			const { width, height, data } = utils.PNG.sync.read(await list.screenshot());
			const i = 4 * ((bottom ? height - 6 : 5) * width + width - 4);
			assert.deepEqual([...data.slice(i,i+3)], [237,29,190], 'Sidebar fade obscures the scrollbar thumb');
		}
		await page.mouse.move(800, 450);
		assert.equal(await visibility(), 'hidden');
		const messages = page.locator('#messages-container');
		const measure = await messages.evaluate(el => {
			el.scrollTop = el.scrollHeight;
			const rect = el.getBoundingClientRect(), navbar = document.querySelector('.chat-navbar').getBoundingClientRect();
			return { scrollable: el.scrollHeight > el.clientHeight, headerOffset: rect.top - navbar.bottom,
				bottomHit: document.elementFromPoint(rect.right-4,rect.bottom-3)?.id };
		});
		assert(measure.scrollable && Math.abs(measure.headerOffset) < 1, JSON.stringify(measure));
		assert.equal(measure.bottomHit, 'messages-container');
		const chatImage=utils.PNG.sync.read(await messages.screenshot());
		const pixel=4*((chatImage.height-5)*chatImage.width + chatImage.width-4);
		assert([237,29,190].every((v,i)=>Math.abs(v-chatImage.data[pixel+i])<=2), 'Composer obscures bottom of thumb');
		const row = list.getByText('Scroll test 20', {exact:true});
		await row.evaluate(el => el.scrollIntoView({block:'center'}));
		const box = await row.boundingBox();
		const x = box.x+25, y = box.y+box.height/2;
		await page.mouse.move(x,y);
		const hovered = () => list.locator('.row-hovered .sidebar-entry-title').allTextContents();
		assert.deepEqual(await hovered(), ['Scroll test 20']);
		const afterScroll = page.evaluate(({x,y}) => new Promise(resolve => {
			document.querySelector('.sidebar-scroll-fade').addEventListener('scroll',() => requestAnimationFrame(() => {
				const actual = document.elementFromPoint(x,y)?.closest('[data-sidebar-chat-row]');
				resolve({
					under:actual?.querySelector('.sidebar-entry-title')?.textContent.trim(),
					background:actual && getComputedStyle(actual.querySelector('a')).backgroundColor,
					highlighted:Array.from(document.querySelectorAll('.row-hovered .sidebar-entry-title'),el=>el.textContent.trim())
				});
			}),{once:true});
		}), {x,y});
		await page.mouse.wheel(0,112);
		const { under, highlighted, background } = await afterScroll;
		assert(under && under !== 'Scroll test 20');
		assert.deepEqual(highlighted,[under]);
		assert.notEqual(background,'rgba(0, 0, 0, 0)');
		await page.mouse.move(800, 450);
		assert.deepEqual(await hovered(), []);
	}
	console.log('PASS: chat rail below header and above footer, stable title pixels and sidebar hover in both themes.');
} finally { await browser.close(); server.closeAllConnections(); server.close(); }

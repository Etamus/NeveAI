// Exercise the published sidebar, including a transitive bare import in an external module.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const html = `<!doctype html><html class="scene"><head><style>html.scene body{--scene:ok}</style><script type="importmap">{"imports":{"three":"https://artifact.test/three.module.js"}}</script></head>
<body><button id="classic" onclick="step()">Start</button>
<script>window.addEventListener('load',()=>document.getElementById('classic').dataset.ready='yes');
function step(){document.getElementById('classic').textContent='Done'}</script>
<script type="module" src="https://artifact.test/scene.js"></script></body></html>`;
const scene = `import * as T from 'three';
const renderer = new T.WebGLRenderer({preserveDrawingBuffer:true});
renderer.setSize(128,128); document.body.appendChild(renderer.domElement);
const mark=k=>renderer.domElement.dataset[k]=Number(renderer.domElement.dataset[k]||0)+1;
document.addEventListener('DOMContentLoaded',()=>mark('ready'));
window.addEventListener('load',()=>mark('loaded'));
window.onload=()=>mark('onloaded');
renderer.domElement.onclick=()=>renderer.domElement.requestPointerLock();
const scene = new T.Scene(), camera = new T.PerspectiveCamera(50,1,.1,10);
camera.position.z=3;
const cube=new T.Mesh(new T.BoxGeometry(),new T.MeshBasicMaterial({color:0xff5500}));
scene.add(cube);
renderer.setAnimationLoop(()=>{cube.rotation.y+=.02;renderer.render(scene,camera);renderer.domElement.dataset.angle=cube.rotation.y;});`;
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER, args:['--enable-unsafe-swiftshader']});
try {
	for (const width of [1440,390]) {
		const page=await browser.newPage({viewport:{width,height:900}});
		await installMobileOfflineApi(page);
		await page.route('https://artifact.test/**',async route=>{
			const name=new URL(route.request().url()).pathname.slice(1);
			assert.ok(['scene.js','three.core.js','three.module.js'].includes(name));
			await route.fulfill({contentType:'text/javascript',headers:{'Access-Control-Allow-Origin':'*'},
				body:name==='scene.js'?scene:await readFile('node_modules/three/build/'+name)});
		});
		const history={currentId:'answer',messages:{
			user:{role:'user',id:'user',parentId:null,childrenIds:['answer'],content:'Create a cube'},
			answer:{role:'assistant',id:'answer',parentId:'user',childrenIds:[],done:true,model:'local/mobile-fixture',content:'```html\n'+html+'\n```'}
		}};
		await page.route('**/api/v1/chats/three-test',route=>route.fulfill({json:{id:'three-test',chat:{history,models:['local/mobile-fixture']}}}));
		await page.goto((process.env.ARTIFACT_BASE??'http://127.0.0.1:8080')+'/c/three-test');
		await page.locator('[data-artifact-open]').first().click();
		const canvas=page.frameLocator('[data-artifact-preview] iframe').locator('canvas[data-angle]');
		await canvas.waitFor({timeout:15000});
		const pixel=await canvas.evaluate(c=>{
			const p=new Uint8Array(4),gl=c.getContext('webgl2');
			gl.readPixels(64,64,1,1,gl.RGBA,gl.UNSIGNED_BYTE,p);return Array.from(p);
		});
		assert.ok(pixel[0]>200 && pixel[2]<20,JSON.stringify(pixel));
		assert.deepEqual(await canvas.evaluate(c=>[c.dataset.ready,c.dataset.loaded,c.dataset.onloaded,getComputedStyle(document.body).getPropertyValue('--scene').trim()]),['1','1','1','ok']);
		assert.ok(!(await page.locator('[data-artifact-preview] iframe').getAttribute('sandbox')).includes('allow-same-origin'));
		const classic=page.frameLocator('[data-artifact-preview] iframe').locator('#classic[data-ready=yes]');
		await classic.click();
		assert.equal(await classic.innerText(),'Done');
		await canvas.click();
		await canvas.evaluate(async c=>{
			for(let n=0;n<50 && document.pointerLockElement!==c;n++) await new Promise(r=>setTimeout(r,20));
			if(document.pointerLockElement!==c) throw Error('Pointer lock missing after canvas click');
			document.exitPointerLock();
		});
		const angle=await canvas.getAttribute('data-angle');
		await canvas.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
		assert.notEqual(await canvas.getAttribute('data-angle'),angle);
		await page.screenshot({path:`logs/artifact-three-${width}.png`});
		console.log('PASS Three.js',width,pixel);
		if (width === 1440) {
			const results = await page.locator('[data-artifact-preview] iframe').evaluate(async original => {
				const f = original.cloneNode(false);
				const loaded = new Promise(resolve => f.onload = resolve);
				document.body.append(f);
				const {port1,port2} = new MessageChannel();
				const receive = () => new Promise((resolve,reject) => {
					const timer=setTimeout(()=>reject(Error('Preview timed out')),3000);
					port1.onmessage=e=>{clearTimeout(timer);resolve(e.data)};
				});
				try {
					await loaded;
					let reply = receive();
					f.contentWindow.postMessage({type:'neve-preview-connect'},'*',[port2]);
					await reply;
					const results = [];
					for (const js of ['throw Error("run:"+(window.runs=(window.runs||0)+1))',
						'throw Error("run:"+(window.runs=(window.runs||0)+1))',
						'if(window.runs!==1)throw Error("Duplicate side effect")']) {
						reply=receive();
						port1.postMessage({type:'update',packet:{js,html:'<main></main>',css:'',files:[],live:false}});
						const data=await reply;results.push(data.message??data.type);
					}
					return results;
				} finally {port1.close();f.remove()}
			});
			assert.deepEqual(results,['run:1','run:1','applied']);
		}
		await page.close();
	}
} finally { await browser.close(); }

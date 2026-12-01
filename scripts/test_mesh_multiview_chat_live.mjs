// Opt-in: runs a real GPU generation through a temporary chat on the local backend.
import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import {createServer} from 'node:http';
import sirv from 'sirv';
import { createRequire } from 'node:module';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

const base='http://127.0.0.1:8080';
const {build}=createRequire(import.meta.resolve('vite'))('esbuild');
const state=await (await fetch(base+'/llamacpp/media-state')).json();
assert.equal(state.busy,false);
assert.deepEqual(state.loaded_models,[],'Live test requires an idle GPU without a resident LLM.');
assert.deepEqual((await (await fetch(base+'/api/tasks')).json()).tasks,[]);
const browser=await chromium.launch({args:['--enable-webgl','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page=await browser.newPage({viewport:{width:1440,height:900}});
const assets=createServer(sirv('build',{single:true}));
await new Promise(resolve=>assets.listen(0,'127.0.0.1',resolve));
let resultId,headers={};
const sourceIds=new Set();
try {
	const script=await build({stdin:{contents:'import * as T from "three";window.THREE=T;',resolveDir:process.cwd()},bundle:true,write:false,format:'iife'});
	await page.addScriptTag({content:script.outputFiles[0].text});
	const images=await page.evaluate(()=>{
		const T=window.THREE, scene=new T.Scene(), camera=new T.PerspectiveCamera(20,1,.1,100);
		const renderer=new T.WebGLRenderer({alpha:true,antialias:true});renderer.setSize(384,384);
		function part(geometry,color,x=0,y=0,z=0){
			const mesh=new T.Mesh(geometry,new T.MeshStandardMaterial({color,side:T.DoubleSide}));
			mesh.position.set(x,y,z);scene.add(mesh);return mesh;
		}
		// One mug, photographed from calibrated sides. A contrasting rear badge makes the views distinct.
		part(new T.CylinderGeometry(.68,.57,1.36,64),'#ad4c2d');
		part(new T.TorusGeometry(.34,.09,20,64),'#ad4c2d',.69,.06);
		part(new T.CircleGeometry(.18,32),'#e8c94a',0,0,-.67).rotation.y=Math.PI;
		scene.add(new T.AmbientLight(0xffffff,2));
		const light=new T.DirectionalLight(0xffffff,2); light.position.set(3,5,4);scene.add(light);
		const result=[0,Math.PI].map(angle=>{
			camera.position.set(Math.sin(angle)*6,.15,Math.cos(angle)*6);camera.lookAt(.12,0,0);
			renderer.render(scene,camera);return renderer.domElement.toDataURL().split(',')[1];
		});
		renderer.dispose();return result;
	});
	assert.notEqual(images[0],images[1]);
	await page.route(url=>url.pathname==='/'||url.pathname.startsWith('/_app/'),async route=>{
		const path=new URL(route.request().url()).pathname;
		await route.fulfill({response:await page.request.get('http://127.0.0.1:'+assets.address().port+path)});
	});
	await page.goto(base+'/?temporary-chat=true',{waitUntil:'networkidle'});
	await page.locator('#input-menu-button').click();
	await page.getByRole('button',{name:/Criar modelo|Create model/}).click();
	await page.locator('[data-model3d-integration]').waitFor();
	await page.locator('#mesh-quality-dropdown-container > button').click();
	const slider=page.getByRole('slider',{name:/Qualidade de geração|Generation quality/i});
	await slider.press('Home');await slider.press('ArrowRight');await slider.press('Escape');
	for (const [i,buffer] of images.entries()) {
		const slot=page.locator('[data-model3d-view]:visible').nth(i);
		await slot.waitFor({timeout:5000});
		const [chooser]=await Promise.all([page.waitForEvent('filechooser',{timeout:6000}),slot.click({position:{x:20,y:20},timeout:6000})]);
		await chooser.setFiles({name:(i?'back':'front')+'.png',mimeType:'image/png',buffer:Buffer.from(buffer,'base64')});
		await page.waitForFunction(()=>document.querySelector('#send-message-button')?.disabled===false);
	}
	const req=page.waitForRequest(r=>r.url().endsWith('/api/chat/completions')&&r.method()==='POST');
	await page.locator('#send-message-button').click();
	const payload=(await req).postDataJSON();
	const token=await page.evaluate(()=>localStorage.token);
	headers=token?{Authorization:'Bearer '+token}:{};
	assert.equal(payload.parent_message.files.length,2);
	for (const file of payload.parent_message.files) if (file.id) sourceIds.add(file.id);
	assert(payload.features.model3d_generation && payload.features.model3d_quality==='draft');
	assert(payload.chat_id.startsWith('local:'),'Do not create persistent chats.');
	const result=page.locator('[data-mesh-result]').first(), start=Date.now();
	await Promise.race([result.waitFor({timeout:900000}),page.getByText(/Falha ao criar modelo 3D|Failed to create 3D model/i).first().waitFor({timeout:900000}).then(()=>{throw Error('3D generation failed');})]);
	resultId=await result.getAttribute('data-mesh-result');
	const output=await page.request.get(base+'/api/v1/files/'+resultId+'/content',{headers});
	assert(output.ok());const glb=await output.body();
	assert.equal(glb.toString('ascii',0,4),'glTF');
	const manifest=JSON.parse(glb.toString('utf8',20,20+glb.readUInt32LE(12)));
	const vertices=manifest.meshes.flatMap(m=>m.primitives).reduce((n,p)=>n+manifest.accessors[p.attributes.POSITION].count,0);
	assert(vertices>0 && manifest.textures?.length);
	const canvas=result.locator('canvas[aria-label]');await canvas.scrollIntoViewIfNeeded();
	await page.waitForFunction(()=>document.querySelector('[data-mesh-result] canvas')?.width>300);
	await mkdir('logs/mesh-multiview-chat',{recursive:true});
	const shot=await canvas.screenshot({path:'logs/mesh-multiview-chat/result.png'});
	await canvas.hover();await page.mouse.down();await page.mouse.move(900,450,{steps:8});await page.mouse.up();
	assert(!(await canvas.screenshot()).equals(shot),'Orbit should change the rendered image.');
	console.log('PASS live temporary chat -> textured GLB -> interactive viewer:',{vertices,bytes:glb.length,seconds:Math.round((Date.now()-start)/1000)});
} catch(error) {
	console.error((await page.locator('body').innerText()).slice(-1300));
	await page.screenshot({path:'logs/multiview-ui-debug.png'});
	throw error;
} finally {
	if(resultId) sourceIds.add(resultId);
	for(const id of sourceIds) await page.request.delete(base+'/api/v1/files/'+encodeURIComponent(id),{headers}).catch(()=>{});
	await browser.close();
	await new Promise(resolve=>assets.close(resolve));
}

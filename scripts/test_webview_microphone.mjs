import assert from 'node:assert/strict';
import { spawn, execFile } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdir, mkdtemp, readFile, readdir, copyFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { compile } from 'svelte/compiler';

const root = process.cwd();
const { build } = createRequire(import.meta.resolve('vite'))('esbuild');
const state = JSON.parse(await readFile('.desktop/installed.json', 'utf8'));
const profile = await mkdtemp(path.join(tmpdir(), 'neve-test-mic-'));
// Fixed WebView2 uses the host's explicit browser options. Inject only the fake
// capture device in the test build, never auto-grant microphone permission.
const host = path.join(profile,'MicFixture.exe');
const libs = ['Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll'];
for (const name of [...libs,'WebView2Loader.dll'])
	await copyFile(path.join(root,'.desktop',path.dirname(state.host),name),path.join(profile,name));
const source = await readFile('desktop/NeveWindow.cs','utf8');
assert(source.includes('"--disable-backgrounding-occluded-windows"'));
await writeFile(path.join(profile,'MicFixture.cs'),source
	.replace('"--disable-backgrounding-occluded-windows"','"--disable-backgrounding-occluded-windows --use-fake-device-for-media-stream --force-device-scale-factor=" + Environment.GetEnvironmentVariable("MIC_TEST_DPR")')
	.replace('var core = view.CoreWebView2;', 'view.ZoomFactor = Double.Parse(Environment.GetEnvironmentVariable("MIC_TEST_ZOOM"), System.Globalization.CultureInfo.InvariantCulture); var core = view.CoreWebView2;')
	.replace('card.Focus();', `card.Focus();
            var start = card.PointToScreen(new System.Windows.Point());
            var end = card.PointToScreen(new System.Windows.Point(card.ActualWidth, card.ActualHeight));
            File.WriteAllText(Path.Combine(profile, "card.json"), json.Serialize(new[]{end.X-start.X,end.Y-start.Y}));`));
await promisify(execFile)(path.join(process.env.SystemRoot,'Microsoft.NET/Framework64/v4.0.30319/csc.exe'),
	['/nologo','/target:winexe','/platform:x64','/win32manifest:desktop/app.manifest','/out:'+host,...['System.dll','System.Core.dll','System.Drawing.dll','System.Windows.Forms.dll','System.Web.Extensions.dll','System.Xaml.dll',...['WindowsBase.dll','PresentationCore.dll','PresentationFramework.dll'].map(n=>path.join(process.env.SystemRoot,'Microsoft.NET/Framework64/v4.0.30319/WPF',n)),...libs.map(n=>path.join(profile,n))].map(n=>'/r:'+n),path.join(profile,'MicFixture.cs')],{windowsHide:true});
// Exercise the desktop Delete chat layout with the app's already-built Tailwind CSS.
const assets = 'build/_app/immutable/assets';
const css = await readFile(path.join(assets,(await readdir(assets)).find(f=>/^0\..+\.css$/.test(f))), 'utf8');
const chatItem = await readFile('src/lib/components/layout/Sidebar/ChatItem.svelte','utf8');
const deleteDialog = chatItem.match(/<DeleteConfirmDialog\b[\s\S]*?<\/DeleteConfirmDialog>/)[0];
const fixture = `<script>
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { readable } from 'svelte/store';
	import { setContext } from 'svelte';
	const i18n = readable({ t: text => text }); setContext('i18n', i18n);
	let showDeleteConfirm = true, title = 'Example', id = 'fixture';
	const deleteChatHandler = () => {};
	</script>${deleteDialog}`;
const bundle = await build({
	stdin:{contents:"import {mount} from 'svelte'; import Fixture from 'mic-fixture'; mount(Fixture,{target:document.body});", resolveDir:root},
	bundle:true, write:false, conditions:['browser'], alias:{$lib:path.join(root,'src/lib')},
	plugins:[{name:'dialog-fixture',setup(plugin){
		plugin.onResolve({filter:/^mic-fixture$/},()=>({path:'Fixture.svelte',namespace:'fixture'}));
		plugin.onResolve({filter:/^\$lib\/stores$/},()=>({path:'stores',namespace:'fixture'}));
		plugin.onLoad({filter:/^stores$/,namespace:'fixture'},()=>({contents:"import {readable} from 'svelte/store'; export const mobile=readable(false), settings=readable({});",resolveDir:root}));
		plugin.onLoad({filter:/\.svelte$/},async({path:filename,namespace})=>({
			contents:compile(namespace==='fixture'?fixture:await readFile(filename,'utf8'),{filename,generate:'client'}).js.code,
			resolveDir:namespace==='fixture'?root:path.dirname(filename)
		}));
	}}]
});
let report, scale, reference;
const server = createServer((req, res) => {
	if (req.url === '/app.css') { res.setHeader('Content-Type','text/css'); res.end(css); return; }
	if (req.url === '/fixture.js') { res.setHeader('Content-Type','text/javascript'); res.end(bundle.outputFiles[0].text); return; }
	if (req.url.startsWith('/reference/')) { reference=JSON.parse(decodeURIComponent(req.url.slice(11))); res.end(); return; }
	if (req.url.startsWith('/result/')) {
		console.log('Device result:',decodeURIComponent(req.url.slice(8))); report?.(req.url.slice(8)); res.end(); return;
	}
	res.setHeader('Content-Type', 'text/html; charset=utf-8');
	res.end(`<!doctype html><html lang="pt-BR" class="dark" style="background:#171717"><link rel="stylesheet" href="/app.css"><body>
	<script src="/fixture.js"></script>
	<script>addEventListener('load',async()=>{
		chrome.webview.postMessage({type:'neve:theme', dark:true, lang:'pt-BR'});
		chrome.webview.postMessage({type:'neve:ready'});
		document.styleSheets[0].insertRule(':root { --app-text-scale: ${scale} !important }',0);
		const rect=document.querySelector('.fixed > .m-auto').getBoundingClientRect();
		await fetch('/reference/'+encodeURIComponent(JSON.stringify([rect.width*devicePixelRatio,rect.height*devicePixelRatio])));
		navigator.mediaDevices.getUserMedia({audio:true}).then(stream=>{
			const label=stream.getAudioTracks()[0]?.label;
			stream.getTracks().forEach(track=>track.stop());
			fetch('/result/'+encodeURIComponent(label));
		},err=>fetch('/result/'+err.name));
	});</script></body></html>`);
});
server.listen(0, '127.0.0.1'); await once(server, 'listening');
try {
	for (const action of ['deny','escape','outside','allow','narrow']) {
		const allow = action === 'allow';
		scale = {deny:1,escape:1.15,outside:1.25,allow:1.15,narrow:1.15}[action];
		const zoom = {deny:1,escape:1,outside:1.25,allow:0.8,narrow:1}[action];
		reference = null;
		await mkdir(path.join(profile,action));
		await writeFile(path.join(profile,action,'window-state.json'),JSON.stringify({
			maximized:false, normal_rect:{left:80,top:80,right:action==='narrow'?630:1280,bottom:800}
		}));
		const result = new Promise(resolve => { report = resolve; });
		const child = spawn(host, [
			'--root',root,'--runtime',path.join(root,'.desktop',state.runtime),
			'--profile',path.join(profile,action,'profile'),'--url','http://127.0.0.1:'+server.address().port
		], {windowsHide:true,env:{...process.env,NEVE_WEBVIEW2_TEST_MODE:'1',MIC_TEST_ZOOM:String(zoom),MIC_TEST_DPR:action==='outside'?'1.25':'1'}});
		let timer;
		try {
			// Invoke only a button in our isolated host's consent window.
			const script = `$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$ae=[Windows.Automation.AutomationElement]
$owner=[Windows.Automation.PropertyCondition]::new($ae::ProcessIdProperty,[int]${child.pid})
$name=[Windows.Automation.PropertyCondition]::new($ae::NameProperty,'${allow?'Permitir':'Agora não'}')
$english=[Windows.Automation.PropertyCondition]::new($ae::NameProperty,'${allow?'Allow':'Not now'}')
$names=[Windows.Automation.OrCondition]::new($name,$english)
$condition=[Windows.Automation.AndCondition]::new($owner,$names)
$deadline=[DateTime]::UtcNow.AddSeconds(20)
do {
 $button=$ae::RootElement.FindFirst([Windows.Automation.TreeScope]::Descendants,$condition)
 if ($button -and $button.Current.IsEnabled) {
  if ($env:NEVE_MIC_SCREENSHOT -and ${action==='deny'?'$true':'$false'}) {
   Add-Type -AssemblyName System.Drawing
   Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class CaptureDpi { [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context); }'
   [void][CaptureDpi]::SetThreadDpiAwarenessContext([IntPtr](-4))
   $headingName=[Windows.Automation.PropertyCondition]::new($ae::NameProperty,'Permitir acesso ao microfone?')
   $type=[Windows.Automation.PropertyCondition]::new($ae::ControlTypeProperty,[Windows.Automation.ControlType]::Text)
   $heading=$ae::RootElement.FindFirst([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.AndCondition]::new($owner,$headingName,$type))
   $top=$heading.Current.BoundingRectangle
   $bottom=$button.Current.BoundingRectangle
   $unit=$bottom.Height/28
   $margin=[Math]::Ceiling(41*$unit)
   $y=[int]($top.Y-37*$unit)
   $bitmap=New-Object Drawing.Bitmap ([int]($top.Width+2*$margin)),([int]($bottom.Bottom+37*$unit-$y))
   $graphics=[Drawing.Graphics]::FromImage($bitmap)
   try {
    $graphics.CopyFromScreen([int]($top.X-$margin),$y,0,0,$bitmap.Size)
    $bitmap.Save($env:NEVE_MIC_SCREENSHOT,[Drawing.Imaging.ImageFormat]::Png)
   } finally {$graphics.Dispose(); $bitmap.Dispose()}
  }
  if ('${action}' -in 'escape','outside') {
   Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class DialogInput { [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr window, uint message, IntPtr w, IntPtr l); [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y); }'
   $hwnd=[DialogInput]::GetForegroundWindow()
   $window=$ae::FromHandle($hwnd)
   if ($window.Current.ProcessId -ne ${child.pid} -or $window.Current.Name -notin 'Permitir acesso ao microfone?','Allow microphone access?') {throw 'Unexpected active window'}
   if ('${action}' -eq 'escape') {
    [void][DialogInput]::PostMessage($hwnd,256,[IntPtr]27,[IntPtr]0)
   } else {
    $bounds=$window.Current.BoundingRectangle
    [void][DialogInput]::SetCursorPos([int]$bounds.Left+8,[int]$bounds.Top+8)
    [void][DialogInput]::PostMessage($hwnd,513,[IntPtr]1,[IntPtr]524296)
    [void][DialogInput]::PostMessage($hwnd,514,[IntPtr]0,[IntPtr]524296)
   }
  } else { $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() }
  exit 0
 }
 Start-Sleep -Milliseconds 100
} while ([DateTime]::UtcNow -lt $deadline)
throw 'Microphone permission button missing'`;
			await promisify(execFile)('powershell.exe',['-NoProfile','-EncodedCommand',Buffer.from(script,'utf16le').toString('base64')],{windowsHide:true,timeout:25000});
			const answer = decodeURIComponent(await Promise.race([result,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('No permission result')),10000);})]));
			if (allow) assert.match(answer,/fake/i); else assert.equal(answer,'NotAllowedError');
			const native = JSON.parse(await readFile(path.join(profile,action,'profile','card.json'),'utf8'));
			console.log('Physical px: native %j, delete reference %j (UI %s, zoom %s)',native,reference,scale,zoom);
			assert(reference && native.every((size,i)=>Math.abs(size-reference[i])<=3),'Dialog sizes differ by more than 3 physical pixels');
			if (action==='narrow') assert(reference[0] < 512*scale-10,'Narrow case must exercise the viewport gutters');
			console.log('PASS: native permission',action);
		} finally { clearTimeout(timer); const closed=once(child,'exit'); child.kill(); if(child.exitCode===null) await closed; }
	}
} finally { server.closeAllConnections(); server.close(); }

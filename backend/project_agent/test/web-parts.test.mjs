import assert from 'node:assert/strict';
import test from 'node:test';
import manifest from '../package.json' with { type: 'json' };
import {correctDocument} from '../correct-document.mjs';
import {formatOf,validateDocument} from '../static-check.mjs';

test('frontend extension table routes every advertised part, independent of editor hints',()=>{
  for (const [ext,format] of Object.entries(manifest.webPartFormats))
    assert.equal(formatOf('part.'+ext.toUpperCase(),'text'),format);
  assert.equal(formatOf('app.ts','tsx'),'ts');
  assert.equal(formatOf('app.tsx','ts'),'tsx');
  assert.equal(formatOf('icon.svg','html'),'svg');
});

test('attachments without a web extension never reach inference, even with a web hint',async()=>{
  for (const filename of ['report.txt','notes.md','paper.pdf','table.csv','slide.pptx','icon.svg.xml','tsx']) {
    let calls=0;
    const result=await correctDocument({filename,language:'tsx',source:'report',diagnostic:'preview failed',model:'fixture'},
      {request:async()=>{calls++;throw Error('Unexpected inference');}});
    assert.equal(calls,0,filename);
    assert.equal(result.ok,false,filename);
    assert.ok(!Object.hasOwn(result,'source'),filename);
  }
  for (const format of ['text','xml','unknown'])
    await assert.rejects(validateDocument('report',format),/Unsupported web part/);
});

test('TypeScript and TSX parse without evaluation, import resolution or type checking',async()=>{
  const ts='import "unavailable:module";\ninterface P { n: number }\nexport const id = <T>(x: T): T => x;\nthrow Error("never run");';
  const tsx='type P = { n: number };\nexport const View = ({n}: P) => <svg><text>{n}</text></svg>;';
  assert.equal((await validateDocument(ts,'ts')).ok,true);
  assert.equal((await validateDocument(tsx,'tsx')).ok,true);
  for (const [source,format,line] of [['// @ts-ignore\nconst n: = 3;','ts',2],[tsx,'ts',2],
    ['type P = {};\nconst view = <main></span>;','tsx',2]]) {
    await assert.rejects(validateDocument(source,format),new RegExp('^Error: JavaScript '+line+':\\d+: '+format.toUpperCase()));
  }
});

test('SVG requires a well-formed SVG root and never resolves resources or DTDs',async()=>{
  const svg='<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><image href="unavailable:image"/>'+
    '<script><![CDATA[throw Error("never run")]]></script></svg>';
  assert.equal((await validateDocument(svg,'svg')).ok,true);
  for (const source of ['<svg>\n<g></svg>','<html/>','<svg xmlns="urn:not-svg"/>','<svg/><svg/>',
    '<svg>&undeclared;</svg>','<!DOCTYPE svg SYSTEM "unavailable:dtd"><svg/>']) {
    await assert.rejects(validateDocument(source,'svg'),/^Error: HTML \d+:\d+: SVG/);
  }
});

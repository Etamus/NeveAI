// Runs only in the disposable, offline browser frame. Compare two renders of
// the same scene without changing the visible framebuffer or the saved source.
export function renderedPixels(object, camera, scene, renderer, three) {
  if (!object?.isObject3D || !camera?.isCamera || !scene?.isScene ||
      typeof three?.WebGLRenderTarget !== 'function' ||
      !['render','getRenderTarget','setRenderTarget','readRenderTargetPixels'].every(method=>typeof renderer?.[method]==='function')) return null;
  let inScene=false;
  for(let node=object,depth=0;node && depth<64;node=node.parent,depth++) {
    if(node.visible===false) return 0;
    if(node===scene) { inScene=true; break; }
  }
  if(!inScene) return 0;
  const width=128, height=86, original=new Uint8Array(width*height*4), hidden=new Uint8Array(original.length);
  const target=new three.WebGLRenderTarget(width,height), previous=renderer.getRenderTarget();
  const visible=object.visible, autoClear=renderer.autoClear, shadows=renderer.shadowMap;
  const autoUpdate=shadows?.autoUpdate, needsUpdate=shadows?.needsUpdate;
  try {
    renderer.autoClear=true;
    if(shadows) { shadows.autoUpdate=false; shadows.needsUpdate=false; }
    renderer.setRenderTarget(target);
    renderer.render(scene,camera);
    renderer.readRenderTargetPixels(target,0,0,width,height,original);
    object.visible=false;
    renderer.render(scene,camera);
    renderer.readRenderTargetPixels(target,0,0,width,height,hidden);
    let changed=0;
    for(let i=0;i<original.length;i+=4) {
      if(Math.abs(original[i]-hidden[i])+Math.abs(original[i+1]-hidden[i+1])+Math.abs(original[i+2]-hidden[i+2])>18) changed++;
    }
    return changed;
  } finally {
    object.visible=visible;
    if(shadows) { shadows.autoUpdate=autoUpdate; shadows.needsUpdate=needsUpdate; }
    renderer.autoClear=autoClear;
    try { renderer.setRenderTarget(previous); } finally { target.dispose(); }
  }
}

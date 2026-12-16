// Execute the generated browser scripts against disposable synthetic page events.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const folder = process.argv[2];
const magnet = 'magnet:?xt=urn:btih:' + 'a'.repeat(40);
const pattern = 'https://example.test/*';
let sent = [], listeners = {}, changed, button = 3;
class Anchor {
  constructor(href) { this.href = href; }
}
const storage = {
  local: {get: async () => ({mouseButton:button, enabledSites:{[pattern]:true}})},
  onChanged: {addListener: fn => {changed=fn;}},
};
const ctx = {
  HTMLAnchorElement: Anchor, location:{protocol:'https:',hostname:'example.test'},
  chrome:{storage,runtime:{sendMessage:async message=>sent.push(message)}},
  window:{addEventListener:(event,fn)=>{listeners[event]=fn;}}
};
vm.runInNewContext(fs.readFileSync(folder+'/mouse.js','utf8'),ctx);
async function main() {
  await new Promise(resolve=>setImmediate(resolve));
  function fire(type, number, href, trusted=true) {
    let prevented=false;
    listeners[type]({type,button:number,isTrusted:trusted,composedPath:()=>[{},new Anchor(href)],
      preventDefault:()=>{prevented=true;},stopImmediatePropagation:()=>{}});
    return prevented;
  }
  assert(!fire('pointerdown',3,'https://example.test'));
  assert(!fire('pointerdown',0,magnet));
  assert(!fire('pointerdown',3,magnet,false));
  assert(fire('pointerdown',3,magnet));
  assert(fire('mousedown',3,magnet));
  assert(fire('mouseup',3,magnet));
  assert(fire('auxclick',3,magnet));
  assert.equal(sent.length,1);
  assert.equal(sent[0].link,magnet);
  for (const number of [1,4]) {
    changed({mouseButton:{newValue:number}},'local');
    assert(fire('pointerdown',number,magnet));
    assert(fire('auxclick',number,magnet));
  }
  changed({enabledSites:{newValue:{}}},'local');
  assert(!fire('pointerdown',4,magnet));
  assert.equal(sent.length,3);
  // Worker verifies site permissions before forwarding a mouse event to native host.
  let message, command, menu, native = [], permitted=true, siteEnabled=true;
  const action={setBadgeText:async()=>{},setBadgeBackgroundColor:async()=>{},setTitle:async()=>{}};
  const ctx2={URL, chrome:{
    storage:{local:{get:async()=>({enabledSites:{[pattern]:siteEnabled}}),set:async()=>{}}},
    contextMenus:{create:()=>{},removeAll:cb=>cb(),onClicked:{addListener:fn=>{menu=fn;}}},
    permissions:{contains:async()=>permitted}, action,
    scripting:{executeScript:async()=>[{result:magnet}]},
    commands:{onCommand:{addListener:fn=>{command=fn;}}},
    runtime:{onInstalled:{addListener:()=>{}},sendNativeMessage:async(host, request)=>{native.push([host,request.link]);return {status:'added'};},
      onMessage:{addListener:fn=>{message=fn;}}}
  }};
  vm.runInNewContext(fs.readFileSync(folder+'/background.js','utf8'),ctx2);
  const request = () => new Promise(resolve=>message({type:'capture',link:magnet},{tab:{id:1},url:'https://example.test/a'},resolve));
  assert.equal((await request()).status,'added');
  permitted=false;
  assert.equal((await request()).status,'invalid');
  permitted=true; siteEnabled=false;
  assert.equal((await request()).status,'invalid');
  await command('capture-hovered',{id:1});
  await menu({menuItemId:'capture-link',linkUrl:magnet},{id:1});
  assert.equal(native.length,3);
  assert.equal(native[0][1],magnet);
  console.log('Mouse assignment, exact URI, permission gates and keyboard dispatch passed.');
}
main().catch(error=>{console.error(error);process.exitCode=1;});

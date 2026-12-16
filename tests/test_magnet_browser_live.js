// Real Chromium integration: no real user profile or internet pages.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const http = require('node:http');
const repo=path.resolve(__dirname,'..');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'lwt-browser-'));
const env={...process.env, XDG_CONFIG_HOME:path.join(temp,'config'), XDG_DATA_HOME:path.join(temp,'data'), XDG_STATE_HOME:path.join(temp,'state'), PYTHONPATH:path.join(repo,'support')};
const link='magnet:?xt=urn:btih:'+'a'.repeat(40);
const second='magnet:?xt=urn:btih:'+'b'.repeat(40);
const server=http.createServer((req,res)=>{
  res.setHeader('Content-Type','text/html');
  res.end('<a id="first" href="'+link+'">First magnet</a><br><a id="second" href="'+second+'">Second magnet</a><br><a id="normal" href="#normal">Normal link</a>');
});
let browser;
async function main(){
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const url='http://127.0.0.1:'+server.address().port;
  const pattern='http://127.0.0.1/*';
  const setup=spawnSync('/usr/bin/python3',['-c',`
import magnet_browser as b
from pathlib import Path
import sys, json
folder=b.setup("Chromium", launcher=Path(sys.argv[1]))
print(folder)
print(b.EXTENSION_ID)
`,path.join(repo,'tools/SuperMagnet')],{env,encoding:'utf8'});
  assert.equal(setup.status,0,setup.stderr);
  const [folder,extensionId]=setup.stdout.trim().split('\n');
  const manifestPath=path.join(folder,'manifest.json');
  const manifest=JSON.parse(fs.readFileSync(manifestPath));
  // Grant only disposable loopback fixture access without interacting with a browser permission dialog.
  manifest.host_permissions=[pattern];
  fs.writeFileSync(manifestPath,JSON.stringify(manifest));
  // Chromium builds vary in whether they look in the default config or the chosen test profile.
  const host=path.join(env.XDG_CONFIG_HOME,'chromium','NativeMessagingHosts','io.github.samvgamer.super_magnet.json');
  for (const parent of [path.join(env.XDG_CONFIG_HOME,'google-chrome-for-testing'),path.join(env.XDG_CONFIG_HOME,'google-chrome'),path.join(temp,'profile')]){
    const dir=path.join(parent,'NativeMessagingHosts');
    fs.mkdirSync(dir,{recursive:true});
    fs.copyFileSync(host,path.join(dir,path.basename(host)));
  }
  browser=await chromium.launchPersistentContext(path.join(temp,'profile'),{
    channel:'chromium', headless:true, env,
    args:['--disable-extensions-except='+folder,'--load-extension='+folder]
  });
  let worker=browser.serviceWorkers().find(w=>w.url().includes(extensionId));
  if(!worker) worker=await browser.waitForEvent('serviceworker',{predicate:w=>w.url().includes(extensionId),timeout:15000});
  assert.deepEqual(await worker.evaluate(async () =>
    await chrome.runtime.sendNativeMessage('io.github.samvgamer.super_magnet',{ping:true})),{status:'ready'});
  await worker.evaluate(async ({pattern})=>{
    await chrome.storage.local.set({mouseButton:1,enabledSites:{[pattern]:true}});
    await chrome.scripting.registerContentScripts([{id:'fixture',matches:[pattern],js:['mouse.js'],runAt:'document_start'}]);
  },{pattern});
  const page=browser.pages()[0]||await browser.newPage();
  await page.goto(url);
  await page.waitForTimeout(500);
  await page.locator('#first').click({button:'middle'});
  const collection=path.join(env.XDG_STATE_HOME,'linux-workshop-toolkit','super-magnet','links.json');
  const read=()=>fs.existsSync(collection)?JSON.parse(fs.readFileSync(collection)):[];
  async function waitForCount(n){
    for(let i=0;i<80&&read().length!==n;i++) await new Promise(r=>setTimeout(r,100));
    assert.equal(read().length,n);
  }
  await waitForCount(1);
  await page.locator('#second').click({button:'middle'});
  await waitForCount(2);
  await page.locator('#first').click({button:'middle'});
  await page.waitForTimeout(300);
  assert.deepEqual(read(),[link,second]);
  assert.equal(browser.pages().length,1,'mouse shortcut opened another tab');
  console.log('Real Chromium hovered-link capture and native host roundtrip passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
  if(browser) await browser.close();
  server.close();
  fs.rmSync(temp,{recursive:true,force:true});
});

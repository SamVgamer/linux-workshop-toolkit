"""Opt-in Chromium browser integration. Native messaging is local and magnet-only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import struct
import tempfile

HOST = "io.github.samvgamer.super_magnet"
PUBLIC_KEY = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwJjRTlcgPpmviik6s47YIjEffaTUDRXfuLpsbxb8uej4ySHnl1Wfd1WDK7XHh9hcp48/Zjn1i3Ge1ylsKc46juOzrxCGpiQ9vpEKCDTC6ymn1BLJHBZOk3PBe7ThdJ5F2lAxB0PeOaWUYniK/QQxzSIY1lXc3wz9g+do7QFh7GqyL0qxHsixhkHJG4rTzPqh613FLLHD59annKrhcI/vwwZ9TIQtXD/9ocZQsnncXI9fckIu1WHyo+t9z7VVMXIzsxVVdglKKynXzUw0hjvXiKT9K6En5m+YK6WKGSpz26qkWa9P7nDXh08irNfXKwi4xqbNbGPhjJOkEIIQRQ2rHQIDAQAB"
EXTENSION_ID = "".join(chr(97 + int(ch, 16)) for ch in hashlib.sha256(base64.b64decode(PUBLIC_KEY)).hexdigest()[:32])
ORIGIN = f"chrome-extension://{EXTENSION_ID}/"
MAX_MESSAGE = 65536
BROWSERS = {"Google Chrome": "google-chrome", "Chromium": "chromium", "Brave": "BraveSoftware/Brave-Browser", "Microsoft Edge": "microsoft-edge"}

MANIFEST = {
    "manifest_version": 3, "name": "Super Magnet", "version": "1.5.2",
    "description": "Send a hovered magnet link to Super Magnet without copying it.",
    "key": PUBLIC_KEY,
    "permissions": ["activeTab", "scripting", "nativeMessaging", "storage", "contextMenus"],
    "optional_host_permissions": ["http://*/*", "https://*/*"],
    "background": {"service_worker": "background.js"},
    "action": {"default_popup": "popup.html", "default_title": "Super Magnet"},
    "commands": {"capture-hovered": {"suggested_key": {"default": "Alt+Shift+M"},
                                      "description": "Add hovered magnet link"}}
}

BACKGROUND = r"""
function hoveredMagnet() {
  const hovered = document.querySelectorAll(':hover');
  for (let i = hovered.length - 1; i >= 0; --i) {
    const link = hovered[i].closest('a[href]');
    if (link && /^magnet:\?/i.test(link.href)) return link.href;
  }
  return null;
}
async function capture(link, tabId) {
  let result;
  try {
    if (!link || !/^magnet:\?/i.test(link)) result = {status: 'invalid'};
    else result = await chrome.runtime.sendNativeMessage('io.github.samvgamer.super_magnet', {link});
  } catch (error) { result = {status: 'error', detail: String(error?.message || error)}; }
  const status = result?.status || 'error';
  const label = {added:'Added to Super Magnet', duplicate:'Already collected', invalid:'No valid magnet link', error:'Super Magnet connection unavailable'}[status] || 'Capture failed';
  if (Number.isInteger(tabId)) {
    await chrome.action.setBadgeText({tabId, text: ({added:'✓', duplicate:'=', invalid:'?', error:'!'})[status] || '!'}).catch(()=>{});
    await chrome.action.setBadgeBackgroundColor({tabId,color:status==='added'?'#25816d':status==='duplicate'?'#617899':'#ac5f41'}).catch(()=>{});
    await chrome.action.setTitle({tabId,title: label}).catch(()=>{});
  }
  const detail = result?.detail || label;
  await chrome.storage.local.set({lastCapture:{status,detail}}).catch(()=>{});
  return {status,detail};
}
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => chrome.contextMenus.create({id:'capture-link',title:'Add link to Super Magnet',contexts:['link']}));
});
chrome.contextMenus.onClicked.addListener((info,tab) => {
  if (info.menuItemId === 'capture-link') return capture(info.linkUrl,tab?.id);
});
chrome.commands.onCommand.addListener(async (command, tab) => {
  if (command !== 'capture-hovered' || !tab?.id) return;
  try {
    const results = await chrome.scripting.executeScript({target:{tabId:tab.id}, func:hoveredMagnet});
    await capture(results[0]?.result, tab.id);
  } catch (_) { await capture(null, tab.id); }
});
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (!sender.tab || !Number.isInteger(sender.tab.id) || message?.type !== 'capture') return;
  (async () => {
    try {
      const url = new URL(sender.url);
      const pattern = url.protocol+'//'+url.hostname+'/*';
      const {enabledSites} = await chrome.storage.local.get({enabledSites:{}});
      if (!enabledSites[pattern] || !await chrome.permissions.contains({origins:[pattern]})) {
        await chrome.storage.local.set({lastCapture:{status:'invalid',detail:'Mouse capture is not enabled on this site.'}});
        return {status:'invalid'};
      }
      return await capture(message.link, sender.tab.id);
    } catch (_) { return {status:'error'}; }
  })().then(respond, () => respond({status:'error'}));
  return true;
});
"""

CONTENT = r"""
(() => {
  if (globalThis.__superMagnetMouse) return;
  globalThis.__superMagnetMouse = true;
  const pattern = location.protocol+'//'+location.hostname+'/*';
  let button = -1, pressed = null, enabled = false;
  chrome.storage.local.get({mouseButton:-1,enabledSites:{}}).then(v => { button = v.mouseButton; enabled = !!v.enabledSites[pattern]; });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local') return;
    if (changes.mouseButton) button = changes.mouseButton.newValue ?? -1;
    if (changes.enabledSites) enabled = !!changes.enabledSites.newValue?.[pattern];
  });
  function magnetAt(event) {
    for (const node of event.composedPath()) {
      if (node instanceof HTMLAnchorElement && /^magnet:\?/i.test(node.href)) return node.href;
    }
    return null;
  }
  function suppress(event) { event.preventDefault(); event.stopImmediatePropagation(); }
  function release(event) {
    if (pressed && event.button === pressed.button && magnetAt(event) === pressed.link) suppress(event);
    if (event.type === 'auxclick') pressed = null;
  }
  window.addEventListener('pointerdown', event => {
    pressed = null;
    if (!event.isTrusted || !enabled || button < 0 || event.button !== button) return;
    const link = magnetAt(event);
    if (!link) return;
    pressed = {button, link}; suppress(event);
    chrome.runtime.sendMessage({type:'capture', link}).catch(error=>{
      chrome.storage.local.set({lastCapture:{status:'error',detail:String(error?.message || error)}}).catch(()=>{});
    });
  }, true);
  for (const type of ['mousedown','mouseup','pointerup','auxclick','click']) window.addEventListener(type,release,true);
})();
"""

POPUP_HTML = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Super Magnet</title>
<style>body{font:14px system-ui;padding:14px;width:270px;color:#243044}h2{margin:0 0 12px}label,button{display:block;margin:9px 0}select,button{width:100%;padding:7px}p{line-height:1.4}#status{font-weight:600}</style>
<h2>Super Magnet</h2><label for="mouse">Mouse capture button</label>
<select id="mouse"><option value="-1">Disabled</option><option value="1">Middle / wheel click</option><option value="3">Mouse button 4 (Back)</option><option value="4">Mouse button 5 (Forward)</option></select>
<button id="enable">Enable mouse capture on this site</button><button id="disable">Disable on this site</button>
<button id="keys">Change keyboard shortcut</button><button id="test">Test Super Magnet connection</button><p id="connection" role="status"></p><p id="last" role="status"></p>
<p>Hover over a magnet link and press the chosen button. Only enabled sites receive mouse events; keyboard capture works on demand.</p><p id="status" role="status"></p><script src="popup.js"></script></html>"""

POPUP_JS = r"""
const el = id => document.getElementById(id);
let tab, pattern, scriptId;
async function init() {
  const settings = await chrome.storage.local.get({mouseButton:-1,lastCapture:null});
  el('mouse').value = String(settings.mouseButton);
  if(settings.lastCapture) el('last').textContent='Last capture: '+settings.lastCapture.detail;
  [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  try {
    const url = new URL(tab.url);
    if (!['http:', 'https:'].includes(url.protocol)) throw new Error();
    pattern = url.protocol+'//'+url.hostname+'/*';
    const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(pattern)));
    scriptId = 'site-'+Array.from(bytes).map(b=>b.toString(16).padStart(2,'0')).join('');
    const scripts = await chrome.scripting.getRegisteredContentScripts({ids:[scriptId]});
    el('status').textContent = scripts.length ? (settings.mouseButton < 0 ? 'Site enabled; choose a mouse button above.' : 'Mouse capture enabled on this site.') : 'Mouse capture off on this site.';
  } catch (_) {
    el('enable').disabled = true; el('disable').disabled = true;
    el('status').textContent = 'Open a normal website to enable mouse capture.';
  }
}
el('mouse').onchange = () => chrome.storage.local.set({mouseButton:Number(el('mouse').value)});
el('enable').onclick = async () => {
  try {
    if (Number(el('mouse').value) < 0) { el('status').textContent = 'Select a mouse button first.'; return; }
    if (!pattern || !await chrome.permissions.request({origins:[pattern]})) { el('status').textContent = 'Site access not granted.'; return; }
    const scripts = await chrome.scripting.getRegisteredContentScripts({ids:[scriptId]});
    if (!scripts.length) await chrome.scripting.registerContentScripts([{id:scriptId,matches:[pattern],js:['mouse.js'],runAt:'document_start',persistAcrossSessions:true}]);
    const {enabledSites} = await chrome.storage.local.get({enabledSites:{}});
    enabledSites[pattern] = true;
    await chrome.storage.local.set({enabledSites});
    await chrome.scripting.executeScript({target:{tabId:tab.id},files:['mouse.js']});
    el('status').textContent = 'Mouse capture enabled on this site.';
  } catch (error) { el('status').textContent = 'Could not enable this site: '+String(error?.message || error); }
};
el('disable').onclick = async () => {
  try {
    const {enabledSites} = await chrome.storage.local.get({enabledSites:{}});
    delete enabledSites[pattern];
    await chrome.storage.local.set({enabledSites});
    const scripts = await chrome.scripting.getRegisteredContentScripts({ids:[scriptId]});
    if (scripts.length) await chrome.scripting.unregisterContentScripts({ids:[scriptId]});
    await chrome.permissions.remove({origins:[pattern]});
    el('status').textContent = 'Mouse capture disabled on this site.';
  } catch (error) { el('status').textContent = 'Could not disable this site: '+String(error?.message || error); }
};
el('keys').onclick = () => chrome.tabs.create({url:'chrome://extensions/shortcuts'});
el('test').onclick = async () => {
  el('connection').textContent = 'Testing…';
  try {
    const result = await chrome.runtime.sendNativeMessage('io.github.samvgamer.super_magnet',{ping:true});
    if(result?.status==='ready') el('connection').textContent = 'Connected to Super Magnet.';
    else if(result?.status==='invalid') el('connection').textContent = 'Connected, but the desktop app is older. Update Super Magnet.';
    else el('connection').textContent = 'Unexpected host response. Prepare the extension again.';
  } catch(error) { el('connection').textContent = String(error?.message || error); }
};
init();
"""

def state_root():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share") / "linux-workshop-toolkit/super-magnet-browser"

def browser_manifest(browser):
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
    if browser == "Google Chrome":
        config = Path(os.environ.get("CHROME_CONFIG_HOME") or config)
    return config / BROWSERS[browser] / "NativeMessagingHosts" / (HOST + ".json")

def _write(path, data, mode=0o600, *, replace=False):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ValueError("Refusing a symbolic link at the browser integration path.")
    if path.exists():
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_uid != os.getuid():
            raise ValueError("Unsafe browser integration file.")
        if not replace and path.read_bytes() != data:
            raise ValueError("An unrelated browser integration file already exists.")
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), mode)
            out.write(data)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def setup(browser, *, root=None, launcher=None, manifest_path=None):
    root = root or state_root()
    launcher = launcher or Path.home()/".local/bin/SuperMagnet"
    manifest_path = manifest_path or browser_manifest(browser)
    if not launcher.is_file():
        raise ValueError("Install Super Magnet through Toolkit Manager first.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe browser integration directory.")
    extension = root / "extension"
    marker = root / ".super-magnet-managed"
    if marker.is_symlink() or (marker.exists() and marker.read_text() != HOST):
        raise ValueError("Unrecognised browser integration directory.")
    if not marker.exists() and (extension.exists() or (root/"native-host").exists()):
        raise ValueError("An unrelated browser integration already exists.")
    _write(marker, HOST.encode())
    if extension.is_symlink():
        raise ValueError("Unsafe extension directory.")
    if extension.exists():
        info = extension.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe extension directory.")
    for name, data in {"manifest.json": json.dumps(MANIFEST, indent=2), "background.js": BACKGROUND,
                       "mouse.js": CONTENT, "popup.html": POPUP_HTML, "popup.js": POPUP_JS}.items():
        _write(extension/name, data.encode(), replace=True)
    host = root/"native-host"
    script = ("#!/bin/sh\nlauncher="+shlex.quote(str(launcher))+"\n"
              'target=$(readlink -f -- "$launcher") || exit 1\n'
              '[ -f "$(dirname "$(dirname "$target")")/support/magnet_browser.py" ] || exit 1\n'
              'exec "$launcher" --native-messaging "$@"\n')
    _write(host, script.encode(), 0o700, replace=True)
    manifest = {"name": HOST, "description": "Super Magnet local collector", "path": str(host),
                "type": "stdio", "allowed_origins": [ORIGIN]}
    _write(manifest_path, json.dumps(manifest, indent=2).encode())
    return extension

def disconnect(browser, *, root=None, manifest_path=None):
    root = root or state_root()
    manifest_path = manifest_path or browser_manifest(browser)
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("Unsafe browser registration.")
    data = json.loads(manifest_path.read_text())
    if data != {"name": HOST, "description": "Super Magnet local collector", "path": str(root/"native-host"),
                "type": "stdio", "allowed_origins": [ORIGIN]}:
        raise ValueError("Refusing to remove an unrelated browser registration.")
    manifest_path.unlink()

def native_message(source, output, callback):
    """Read one framed message; never echo URLs or print unframed data."""
    def read_exact(size):
        chunks = bytearray()
        while len(chunks) < size:
            block = source.read(size-len(chunks))
            if not block:
                raise ValueError("Incomplete native message")
            chunks.extend(block)
        return bytes(chunks)
    response = {"status": "error"}
    try:
        size = struct.unpack("=I", read_exact(4))[0]
        if not 0 < size <= MAX_MESSAGE:
            raise ValueError("Invalid native message size")
        request = json.loads(read_exact(size).decode("utf-8"))
        if request == {"ping": True}:
            response = {"status": "ready"}
        elif isinstance(request, dict) and set(request) == {"link"} and isinstance(request["link"], str):
            response = {"status": callback(request["link"])}
        else:
            response = {"status": "invalid"}
    except (ValueError, OSError, TypeError):
        pass
    body = json.dumps(response).encode()
    output.write(struct.pack("=I", len(body)) + body)
    output.flush()

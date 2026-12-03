# Браузерная проверка настройки интеграции.
"""Реальный сервис и локальный HTTP API; браузерный мост и изолированная БД."""
import argparse,json,sys,tempfile,threading
from dataclasses import replace
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project,repo,digest
from api_autodoc.service import dispatch
from examples.tasks_app import create_server

def main(out):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    server=create_server(0,'tasks-stage4','','');thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
            deps=make_deps(Path(tmp));deps=(replace(deps[0],proxy_local_port=server.server_port,platform_base_url='http://127.0.0.1:8000'),*deps[1:]);target=f'http://127.0.0.1:{server.server_port}'
            spec=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8');create_project(deps,{'yaml':spec,'defer_key':True},'tasks-stage4')
            session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox']);page=browser.new_page(viewport={'width':1440,'height':1000});page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.copied=t;}}});</script>"""
            def load():
                page.set_content(dispatch('GET','/projects/tasks-stage4/logs',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000)
            def open_panel(key):
                page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#'+key+'"]').click();expect(page.locator('#contextDialog')).to_be_visible()
            def close():
                page.locator('#contextDialog [data-close-context]:visible').last.click();expect(page.locator('#contextDialog')).to_be_hidden()
            def shot(name):page.screenshot(path=out/name,animations='disabled')
            load();open_panel('integration');expect(page.locator('#keyStatus')).to_be_hidden();expect(page.locator('#keyValue')).to_be_hidden();page.locator('#integrationDirectMode').click();expect(page.locator('#integrationCreateAction')).to_be_visible();expect(page.locator('#proxyForm')).to_be_hidden();page.locator('#integrationProxyMode').click();expect(page.locator('#enableProxy')).to_be_visible();shot('01_not_connected.png');checks.append('deferred key absent before connection')
            page.locator('#proxyTarget').fill('http://127.0.0.1:8000');page.locator('#enableProxy').click();expect(page.locator('#proxyTargetError')).to_contain_text('PROXY_LOCAL_PORT');assert not repo(deps[1]).get('apis','tasks-stage4')['ingest_hash'];checks.append('invalid local address explains configuration and does not issue key')
            page.locator('#proxyTarget').fill(target);page.locator('#enableProxy').click();expect(page.locator('#keyValue')).to_be_visible();expect(page.locator('#proxyConnected')).to_be_visible();expect(page.locator('#proxyCode')).to_contain_text('YOUR_KEY');expect(page.locator('#ingestKey')).to_have_text('••••••••••••••••••••••••••••');shot('02_connected_masked.png');checks.append('first proxy connection creates and masks key')
            page.locator('#copyIngestKey').click();key=page.evaluate('window.copied');assert len(key)>32 and repo(deps[1]).get('apis','tasks-stage4')['ingest_hash']==digest(key);checks.append('inline copy returns real key (clipboard stub)')
            page.locator('#revealIngestKey').click();expect(page.locator('#ingestKey')).to_have_text(key);expect(page.locator('#proxyCode')).to_contain_text(key);page.locator('#copyProxyCode').click();assert key in page.evaluate('window.copied');page.locator('#revealIngestKey').click();expect(page.locator('#proxyCode')).not_to_contain_text(key);checks.append('explicit reveal populates example and hide clears it')
            page.locator('#rotateKey').click();expect(page.locator('#rotateConfirm')).to_be_visible();shot('03_confirm.png');page.locator('#cancelRotate').click();assert repo(deps[1]).get('apis','tasks-stage4')['ingest_hash']==digest(key);checks.append('cancel rotation leaves key valid')
            close();open_panel('settings');expect(page.locator('#settingUrl')).to_have_count(0);page.locator('#captureBodies').check();page.locator('#bodyFieldsGroup summary').click();shot('04_settings.png');page.locator('#saveSettings').click();expect(page.locator('#contextDialog')).to_be_hidden();p0=repo(deps[1]).get('apis','tasks-stage4');assert p0['capture_bodies'] and p0['base_url']==target and p0['proxy_enabled'] and p0['body_fields']==[];checks.append('automatic body capture settings preserve proxy and address')
            r=dispatch('POST','/proxy/tasks-stage4/tasks',headers={'X-Folio-Proxy-Key':key,'Content-Type':'application/json'},deps=deps,raw_body=b'{"title":"Stage 4"}');assert r['statusCode']==201 and r['headers']['X-Folio-Log']=='saved';log=repo(deps[1]).list('logs','tasks-stage4')[0];assert json.loads(log['request_json'])=={'title':'Stage 4'};checks.append('real HTTP proxy and automatic body capture')
            open_panel('integration');expect(page.locator('#keyValue')).to_be_visible();expect(page.locator('#proxyCode')).not_to_contain_text(key);page.locator('#enableProxy').click();expect(page.locator('#enableProxy')).to_be_enabled();assert repo(deps[1]).get('apis','tasks-stage4')['ingest_hash']==digest(key);checks.append('save address does not rotate key')
            page.locator('#rotateKey').click();page.locator('#confirmRotate').click();expect(page.locator('#rotateConfirm')).to_be_hidden();page.locator('#copyIngestKey').click();newkey=page.evaluate('window.copied');assert newkey!=key and repo(deps[1]).get('apis','tasks-stage4')['ingest_hash']==digest(newkey);assert dispatch('GET','/proxy/tasks-stage4/tasks',headers={'X-Folio-Proxy-Key':key},deps=deps)['statusCode']==403;assert dispatch('GET','/proxy/tasks-stage4/tasks',headers={'X-Folio-Proxy-Key':newkey},deps=deps)['statusCode']==200;checks.append('explicit rotation invalidates old key and new key works')
            page.set_viewport_size({'width':390,'height':600});shot('05_mobile.png');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth && document.querySelector("#contextDialog").getBoundingClientRect().bottom<=innerHeight');close();checks.append('mobile dialog footer reachable')
            page.close();page=browser.new_page(viewport={'width':1280,'height':800});page.on('pageerror',lambda e:errors.append(str(e)));page.expose_binding('folioDispatch',call);load();open_panel('integration');expect(page.locator('#keyValue')).to_be_hidden();expect(page.locator('#keyStatus')).to_have_text('Активен');expect(page.locator('#proxyCode')).not_to_contain_text(newkey);shot('06_existing_key.png');checks.append('reload never reveals previous secret')
            page.locator('#disableProxy').click();expect(page.locator('#proxyConnected')).to_be_hidden();assert dispatch('GET','/proxy/tasks-stage4/tasks',headers={'X-Folio-Proxy-Key':newkey},deps=deps)['statusCode']==403;checks.append('disable proxy preserves key but blocks forwarding')
            page.locator('#integrationDirectMode').click();expect(page.locator('#directFields')).to_be_visible();expect(page.locator('#proxyForm')).to_be_hidden();assert repo(deps[1]).get('apis','tasks-stage4')['ingest_hash']==digest(newkey);shot('07_direct.png');checks.append('direct mode keeps shared key and does not toggle proxy')
            browser.close();assert not errors,errors
    finally:server.shutdown();server.server_close();thread.join()
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real service + SQLite + real local upstream; clipboard and browser HTTP bridge simulated'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);main(parser.parse_args().output)

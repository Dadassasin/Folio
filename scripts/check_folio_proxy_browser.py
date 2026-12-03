# Браузерная проверка прокси и журнала.
"""Браузерный интерфейс с изолированной SQLite и реальным локальным API; HTTP-мост для песочницы браузера."""
import argparse,base64,json,sys,tempfile,threading
from dataclasses import replace
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project,generate_project,repo
from api_autodoc.service import dispatch
from examples.tasks_app import create_server

def main(out):
    out.mkdir(parents=True,exist_ok=True)
    server=create_server(0,'tasks-demo','','');thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
            deps=make_deps(Path(tmp));deps=(replace(deps[0],proxy_local_port=server.server_port,platform_base_url='http://127.0.0.1:8000'),*deps[1:])
            project=create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding="utf-8"), 'capture_bodies':True,'body_fields':['id','title','completed']},'tasks-demo');generate_project(deps,'tasks-demo')
            session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox']);page=browser.new_page(viewport={'width':1440,'height':1000});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            page.set_content(dispatch('GET','/projects/tasks-demo/logs',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000)
            page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#integration"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.screenshot(path=out/'01_connect.png',animations='disabled')
            page.locator('#proxyTarget').fill('http://169.254.169.254');page.locator('#enableProxy').click();expect(page.locator('#proxyTargetError')).to_be_visible()
            page.locator('#proxyTarget').fill(f'http://127.0.0.1:{server.server_port}');page.locator('#enableProxy').click();expect(page.locator('#proxyConnected')).to_be_visible();expect(page.locator('#proxyUrl')).to_have_text('http://127.0.0.1:8000/proxy/tasks-demo');expect(page.locator('#proxyCode')).to_contain_text('/proxy/tasks-demo/tasks');page.screenshot(path=out/'02_connected.png',animations='disabled')
            page.locator('#rotateKey').click();page.locator('#cancelRotate').click();expect(page.locator('#rotateConfirm')).to_be_hidden();page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('[data-tab="logs"]')).to_have_attribute('aria-current','page')
            for method,body in [('POST',b'{"title":"Proxy test"}'),('GET',b'')]:
                r=dispatch(method,'/proxy/tasks-demo/tasks',headers={'X-Folio-Proxy-Key':project['ingest_key'],'Content-Type':'application/json'},deps=deps,raw_body=body);assert r['statusCode']==(201 if method=='POST' else 200),r;assert r['headers']['X-Folio-Log']=='saved'
            assert len(repo(deps[1]).list('logs','tasks-demo'))==2
            page.set_content(dispatch('GET','/projects/tasks-demo/logs',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('.activity-table tbody tr')).to_have_count(2,timeout=15000);page.screenshot(path=out/'03_activity.png',animations='disabled')
            page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#integration"]').click();expect(page.locator('#proxyConnected')).to_be_visible();page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=out/'04_mobile.png',animations='disabled');page.locator('#disableProxy').click();expect(page.locator('#proxyConnected')).to_be_hidden();assert dispatch('GET','/proxy/tasks-demo/tasks',headers={'X-Folio-Proxy-Key':project['ingest_key']},deps=deps)['statusCode']==403
            browser.close();assert not errors,errors
            print('Browser: connection, validation error, copyable URL and example, activity persistence, mobile, disconnection; no page errors.')
    finally:server.shutdown();server.server_close();thread.join()
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);main(parser.parse_args().output)

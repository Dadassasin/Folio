# Браузерная проверка оформления интерфейса.
"""Браузерные проверки компактной компоновки интеграции и публикации с реальной диспетчеризацией."""
import json, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project, generate_project
from api_autodoc.service import dispatch
from dataclasses import replace

def main(out):
    out.mkdir(parents=True,exist_ok=True)
    errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));deps=(replace(deps[0],platform_base_url='http://127.0.0.1:8000',proxy_local_port=8101),*deps[1:]);create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')},'tasks-demo');generate_project(deps,'tasks-demo')
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
        page=browser.new_page(viewport={'width':1440,'height':1000});page.on('pageerror',lambda e:errors.append(str(e)));page.expose_binding('folioDispatch',call);page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API');expect(page.locator('#liveDocument')).to_be_visible()
        def panel(name):
            page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#'+name+'"]').click();expect(page.locator('#contextDialog')).to_be_visible()
        def close():
            page.locator('#closeContext').click();expect(page.locator('#contextDialog')).to_be_hidden()
        def shot(name):page.wait_for_timeout(300);page.screenshot(path=out/name,animations='disabled')
        panel('integration');page.locator('#proxyTarget').fill('http://127.0.0.1:8101');page.locator('#enableProxy').click();expect(page.locator('#proxyConnected')).to_be_visible();expect(page.locator('#disableProxy')).to_be_visible();assert not page.locator('#proxyExample').evaluate('e=>e.open');page.locator('#proxyExample summary').click();expect(page.locator('#proxyCode')).to_be_visible();page.locator('#proxyExample summary').click();shot('integration_proxy.png');page.locator('#integrationDirectMode').click();expect(page.locator('#directFields')).to_be_visible();assert not page.locator('#directExample').evaluate('e=>e.open');page.locator('#directExample summary').click();expect(page.locator('#integrationCode')).to_be_visible();page.locator('#directExample summary').click();shot('integration_direct.png');close()
        panel('settings');expect(page.locator('label:has(#captureBodies)')).to_contain_text('Сохранять тела запросов и ответов');shot('settings.png');close()
        panel('spec');page.locator('#advancedSpec summary').click();expect(page.locator('#strictValidation')).to_be_visible();assert page.locator('#strictValidation').evaluate('e=>getComputedStyle(e).height')=='16px';shot('checkbox.png');close()
        page.locator('#openShare').click();expect(page.locator('#shareDialog')).to_be_visible();page.locator('#shareEnabled').check();expect(page.locator('#shareDetails')).to_be_visible();expect(page.locator('#toastText')).to_have_text('Публичный доступ включён');assert page.locator('#viewShare').bounding_box()['x'] < page.locator('#rotateShare').bounding_box()['x'];shot('share.png');page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');shot('share_mobile.png');page.locator('#doneShare').click();expect(page.locator('#shareDialog')).to_be_hidden();browser.close()
    assert not errors,errors
    print(json.dumps({'checks':['proxy layout and collapsed example','direct mode and collapsed example','settings wording','checkbox dimensions','public link actions and mobile layout','toast on share enable'],'page_errors':errors},ensure_ascii=False))
if __name__=='__main__':main(Path(sys.argv[1]))

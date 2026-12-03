# Браузерная проверка экспортированного HTML.
"""Чтение сгенерированного HTML без сети; используем set_content, если переход к файлу запрещён."""
import argparse, json, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect, Error
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.platform import create_project,generate_project,ingest
from api_autodoc.config import ROOT
from api_autodoc.service import dispatch


def main(out):
    out.mkdir(parents=True,exist_ok=True); checks=[];errors=[]; network=[]; modes=[]
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        deps=make_deps(Path(temp));create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8'),'capture_bodies':True},'tasks-demo')
        ingest(deps,'tasks-demo',[{'request_id':'test-export','timestamp':'2026-11-26T12:00:00Z','method':'POST','path':'/tasks','status_code':201,'duration_ms':18,'request_body':{'title':'Уникальный пример'},'response_body':{'id':'42','title':'Уникальный пример','completed':False}}]);run=generate_project(deps,'tasks-demo')
        html=deps[2].get(run['html_key']).decode(); md=deps[2].get(run['markdown_key']).decode()
        path=out/'Tasks_API.html';path.write_text(html,encoding='utf-8');(out/'Tasks_API.md').write_text(md,encoding='utf-8')
        browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        def open_doc(width, height):
            page=browser.new_page(viewport={'width':width,'height':height},offline=True,reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:network.append(r.url) if r.url.startswith(('http:','https:')) else None)
            try:page.goto(path.resolve().as_uri(),timeout=4000);modes.append('file URL')
            except Error as e:
                if 'ERR_BLOCKED_BY_ADMINISTRATOR' not in str(e):raise
                page.close();page=browser.new_page(viewport={'width':width,'height':height},offline=True,reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:network.append(r.url) if r.url.startswith(('http:','https:')) else None)
                page.set_content(html,wait_until='load');modes.append('offline set_content (file navigation blocked by environment)')
            expect(page.locator('h1')).to_have_text('Tasks API');return page
        page=open_doc(1440,900);assert page.locator('.site-header').count()==0;assert page.locator('a[href^="/projects/"]').count()==0;assert page.locator('body').evaluate('e=>getComputedStyle(e).backgroundColor')=='rgb(255, 255, 255)';assert page.locator('main.article').evaluate('e=>getComputedStyle(e).borderTopWidth')=='0px';page.screenshot(path=out/'desktop.png',animations='disabled');checks.append('white document, no header, no server links')
        page.locator('#filterEndpoints').fill('УНИКАЛЬНЫЙ ПРИМЕР');expect(page.locator('[data-endpoint]:visible')).to_have_count(1);post=page.locator('[data-endpoint]:visible');anchor=post.get_attribute('id');page.locator(f'[data-endpoint-nav][href="#{anchor}"]').click();expect(post).to_have_attribute('open','');expect(post).to_contain_text('Уникальный пример');checks.append('search inside actual example and stable navigation')
        page.locator('#filterEndpoints').fill('nonexistent-string');expect(page.locator('#noResults')).to_be_visible();page.locator('[data-clear-doc-search]').click();expect(page.locator('[data-endpoint]:visible')).to_have_count(5);checks.append('empty results and clear search')
        page.locator(f'[data-endpoint-nav][href="#{anchor}"]').click();expect(page.locator(f'#{anchor}')).to_have_attribute('open','');assert page.locator('[data-copy-anchor]').count()==0;page.screenshot(path=out/'method.png',animations='disabled');checks.append('stable method navigation without redundant copy-link control')
        page.locator('#filterEndpoints').fill('nonexistent-string');page.evaluate("window.dispatchEvent(new Event('beforeprint'))");page.emulate_media(media='print');expect(page.locator('[data-endpoint][open]:visible')).to_have_count(5);expect(page.locator('#sidebar')).to_be_hidden();expect(page.locator('.folio-code-copy').first).to_be_hidden();page.evaluate("window.dispatchEvent(new Event('afterprint'))");page.emulate_media(media='screen');expect(page.locator('[data-endpoint]:visible')).to_have_count(0);checks.append('print expands methods and restores original filter and disclosure states');page.close()
        for width in (390,320):
            page=open_doc(width,844);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('.doc-menu-button').click();expect(page.locator('#sidebar')).to_be_visible();page.locator(f'[data-endpoint-nav][href="#{anchor}"]').click();expect(page.locator(f'#{anchor}')).to_have_attribute('open','');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=out/f'mobile-{width}.png',animations='disabled');checks.append(f'mobile navigation and no page overflow at {width}px');page.close()
        # Реальная диспетчеризация приложения в изолированном хранилище, HTTP-адаптер для браузера.
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        page=browser.new_page(viewport={'width':1440,'height':900},reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            res=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':res['statusCode'],'body':res['body'],'headers':res['headers']}
        page.expose_binding('folioDispatch',call);shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
        page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('[data-endpoint]')).to_have_count(5);assert page.locator('#openDocument').count()==0;expect(page.locator('#downloadHTML')).to_be_visible();expect(page.locator('#downloadMarkdown')).to_be_visible();page.screenshot(path=out/'workspace.png',animations='disabled');checks.append('embedded document and two export buttons remain available');page.close();browser.close()
    assert not errors,errors;assert not network,network
    report={'checks':checks,'errors':errors,'external_requests':network,'navigation':modes,'model':'disabled; real local test logs, not live YandexGPT'}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);main(parser.parse_args().output)

# Браузерная проверка документации.
"""Браузерная регрессия сохранённого и встроенного HTML с реальной изолированной диспетчеризацией SQLite."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,ingest,generate_project
from api_autodoc.config import ROOT

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks-with-files.yaml').read_text(encoding="utf-8"), 'capture_bodies':True,'body_fields':['id','title','completed']},'tasks-demo')
        recorded=ingest(deps,'tasks-demo',[{'request_id':'preview-post','timestamp':'2026-11-25T14:18:40Z','method':'POST','path':'/tasks','status_code':201,'duration_ms':18.2,'request_body':{'title':'Review API contract'},'response_body':{'id':'42','title':'Review API contract','completed':False}},{'request_id':'preview-get','timestamp':'2026-11-25T14:18:41Z','method':'GET','path':'/tasks/42','status_code':200,'duration_ms':12.5,'response_body':{'id':'42','title':'Review API contract','completed':False}}]);assert recorded['imported']==2,recorded;generate_project(deps,'tasks-demo')
        session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox']);url='/projects/tasks-demo/docs';res=dispatch('GET',url,headers={'Cookie':cookie},deps=deps);assert res['statusCode']==200,res
        def make(embedded,width=1440,height=1000):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1);page.on('pageerror',lambda e:errors.append(str(e)))
            if embedded:
                def call(source,path,method,body,headers):
                    r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
                page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
                page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#liveDocument')).to_be_visible(timeout=15000)
            else:page.set_content(res['body'],wait_until='load')
            expect(page.locator('[data-endpoint]')).to_have_count(6);return page
        def shot(page,name):page.screenshot(path=out/name,animations='disabled')
        def post(page):return page.locator('[data-endpoint]').filter(has=page.locator('summary > .http-method',has_text='POST')).filter(has=page.locator('summary > .route',has_text='/tasks')).first
        for embedded in [True,False]:
            mode='embedded' if embedded else 'published';page=make(embedded);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');assert page.locator('.first-call').count()==0
            shot(page,'01_workspace.png' if embedded else '05_published.png');checks.append(mode+' overview and six methods')
            e=post(page);key=e.get_attribute('id');page.locator(f'[data-endpoint-nav][href="#{key}"]').click();expect(e).to_have_attribute('open','');expect(page.locator(f'[data-endpoint-nav][href="#{key}"]')).to_have_attribute('aria-current','location');page.wait_for_timeout(500);shot(page,'02_method.png' if embedded else '06_published_method.png');checks.append(mode+' navigation and detail')
            e.locator('summary').first.click();page.wait_for_timeout(250);assert e.get_attribute('open') is None;e.locator('summary').first.click();expect(e).to_have_attribute('open','');page.wait_for_timeout(250);checks.append(mode+' animated disclosure')
            copy=e.locator('.ep-examples .copy').first;copy.click();expect(copy).to_have_text(__import__('re').compile('Скопировано|Выделено'));checks.append(mode+' copy feedback')
            search=page.locator('#filterEndpoints');search.fill('  attachments  ');expect(page.locator('[data-endpoint]:visible')).to_have_count(1);expect(page.locator('#searchStatus')).to_contain_text('1 из 6');shot(page,'03_search.png' if embedded else '07_published_search.png');search.fill('not-found');expect(page.locator('#noResults')).to_be_visible();page.locator('[data-clear-doc-search]').click();expect(page.locator('[data-endpoint]:visible')).to_have_count(6);expect(search).to_be_focused();checks.append(mode+' search, empty and reset');page.close()
        for width in [390,320,1024]:
            page=make(True,width,844);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');
            if width<=740:
                page.locator('.doc-menu-button').click();expect(page.locator('#sidebar')).to_be_visible();e=post(page);key=e.get_attribute('id');page.locator(f'[data-endpoint-nav][href="#{key}"]').click();expect(page.locator('#sidebar')).to_be_hidden();expect(e).to_have_attribute('open','');page.wait_for_timeout(400);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');
                if width==390:shot(page,'04_mobile.png')
            checks.append(f'embedded {width}px');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'saved HTML and real Python dispatch with isolated SQLite; cookies simulated'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage9-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');args=parser.parse_args();main(args.output,args.chromium)

# Браузерная проверка общей согласованности интерфейса.
"""Итоговые проверки визуального единообразия реально созданных документов и оболочки приложения."""
import argparse, json, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project, ingest, generate_project
from api_autodoc.service import dispatch

def main(out):
    out.mkdir(parents=True,exist_ok=True); checks=[]; errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks-with-files.yaml').read_text(encoding="utf-8")},'tasks-demo')
        ingest(deps,'tasks-demo',[{'request_id':'audit-1','timestamp':'2026-11-25T14:00:00Z','method':'GET','path':'/tasks/42','status_code':404,'duration_ms':12}]);generate_project(deps,'tasks-demo')
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        def page_for(path,width=1440,auth=True,standalone=False):
            page=browser.new_page(viewport={'width':width,'height':900});page.on('pageerror',lambda e:errors.append(str(e)))
            if standalone:page.set_content(dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'],wait_until='load');return page
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie if auth else ''},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
            page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load')
            expect(page.locator('#application' if auth else '#loginForm')).to_be_visible();return page
        page=page_for('/',auth=False);expect(page).to_have_title('Вход | Folio');assert page.locator('link[rel=icon]').get_attribute('href').startswith('data:image/svg+xml,');page.close();checks.append('login title and self-contained favicon')
        page=page_for('/');expect(page).to_have_title('Мои API | Folio');expect(page.locator('.nav-home')).to_have_attribute('aria-current','page');page.close();checks.append('home title and current navigation')
        page=page_for('/projects/tasks-demo',390);expect(page.locator('#liveDocument')).to_be_visible();expect(page).to_have_title('Tasks API | Folio')
        assert abs(page.locator('#projectName').bounding_box()['x']-page.locator('#liveDocument').bounding_box()['x'])<2
        assert page.locator('#openDocument').count()==0
        for sel in ['#downloadHTML','#downloadMarkdown','#downloadSpec']:
            a=page.locator(sel);expect(a).to_be_visible();assert a.bounding_box()['height']>=43 and a.evaluate('e=>getComputedStyle(e).borderTopWidth')=='1px'
        page.screenshot(path=out/'01_mobile_aligned.png',animations='disabled');checks.append('mobile heading and export control alignment')
        page.locator('[data-tab=logs]').click();expect(page).to_have_title('Tasks API | Folio');page.close();checks.append('project title remains the API name across tabs')
        page=page_for('/projects/tasks-demo/docs',standalone=True);expect(page.locator('.meta-line')).to_contain_text('1 ошибка');expect(page.locator('[data-endpoint]').first).to_be_visible()
        summary=page.locator('[data-endpoint] summary').first;summary.focus();page.keyboard.press('Tab');summary.focus();state=summary.evaluate("e=>({focused:document.activeElement===e,visible:e.matches(':focus-visible'),offset:getComputedStyle(e).outlineOffset,style:getComputedStyle(e).outlineStyle})");assert state['visible'] and state['offset']=='-3px' and state['style']=='solid',state
        page.screenshot(path=out/'02_keyboard_focus.png',animations='disabled');page.close();checks.append('correct plural and visible keyboard focus in exported document')
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);main(parser.parse_args().output)

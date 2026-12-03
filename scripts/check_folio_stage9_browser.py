# Браузерная проверка сессий и интерфейса.
"""Регрессия этапа 9 с реальной диспетчеризацией, изолированной SQLite и имитацией HTTP cookies."""
import argparse,json,sys,tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from api_autodoc.service import dispatch
from api_autodoc.config import Config,ROOT
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.platform import create_project


def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True)
    checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        cfg=Config(admin_token='stage9-test-key',db_backend='sqlite',storage_backend='local',ai_api_key='',ai_folder_id='',platform_enabled=True)
        store=SQLiteStore(Path(tmp)/'db.sqlite');store.seed()
        deps=(cfg,store,LocalArtifacts(Path(tmp)/'artifacts'),AIDescriber())
        spec=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')
        create_project(deps,{'yaml':spec},'tasks-demo')
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def make(path,width=1440,height=900,logged=True):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1)
            page.on('pageerror',lambda e:errors.append(str(e)))
            session=dispatch('POST','/api/session',{'token':'stage9-test-key'},deps=deps)
            state={'cookie':session['headers']['Set-Cookie'].split(';')[0] if logged else '', 'requests':[]}
            def call(source,path,method,body,headers):
                state['requests'].append((method,path))
                r=dispatch(method,path,body,{**headers,'Cookie':state['cookie']},deps=deps)
                if 'Set-Cookie' in r['headers']:state['cookie']=r['headers']['Set-Cookie'].split(';')[0]
                return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            markup=dispatch('GET',path,deps=deps)['body']
            page.set_content(markup.replace('</head>',shim+'</head>'),wait_until='load')
            return page,state
        def login(page):
            expect(page.locator('#loginForm')).to_be_visible();page.locator('#adminToken').fill('stage9-test-key');page.locator('#signIn').click();expect(page.locator('#application')).to_be_visible()
        for width,height in [(1440,900),(390,844),(320,568)]:
            page,state=make('/help/import',width,height,False)
            expect(page.locator('#helpArticle')).to_be_visible();expect(page.locator('.nav-help')).to_be_visible();expect(page.locator('#login')).to_be_hidden()
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
            expect(page.locator('#helpArticle .folio-code-copy')).to_have_count(2)
            page.screenshot(path=out/f'help_import_{width}.png',full_page=True,animations='disabled')
            page.locator('#helpSearch').fill('PROXY_LOCAL_PORT');expect(page.locator('#helpNav a:visible')).to_have_count(1);expect(page.locator('#helpNav a:visible')).to_have_text('Прокси и ключи');expect(page.locator('#helpResults')).to_contain_text('PROXY_LOCAL_PORT');page.screenshot(path=out/f'help_search_{width}.png',animations='disabled');page.locator('#helpSearch').fill('swagger');expect(page.locator('#helpNav a[href="/help/openapi"]')).to_be_visible()
            page.locator('#helpSearch').fill('zzzzzzz');expect(page.locator('#helpEmpty')).to_be_visible();page.locator('#helpSearch').fill('');expect(page.locator('#helpNav a:visible')).to_have_count(8)
            expect(page.locator('#helpNav a[href="/help/start"]')).to_be_visible();page.close();checks.append(f'public help, search, navigation and no overflow {width}px')
        page,state=make('/connect');expect(page.locator('#application')).to_be_visible();expect(page.locator('.nav-help')).to_be_visible();page.locator('#sourceText').click();page.locator('#specText').fill(spec);expect(page.locator('#connectSubmit')).to_be_enabled();state['cookie']='';page.locator('#specText').fill(spec+'\n# retained draft');expect(page.locator('#loginReason')).to_contain_text('Незавершённый ввод сохранён');page.screenshot(path=out/'session_expired.png',animations='disabled');login(page);expect(page.locator('#specText')).to_have_value(spec+'\n# retained draft');expect(page.locator('#connectSubmit')).to_be_enabled();assert ('POST','/api/projects') not in state['requests'];page.close();checks.append('connect draft restored and revalidated without automatic submission')
        page,state=make('/projects/tasks-demo/settings');expect(page.locator('#contextDialog')).to_be_visible();page.locator('#settingName').fill('Unsaved task name');state['cookie']='';page.locator('#saveSettings').click();expect(page.locator('#loginReason')).to_contain_text('Сессия завершилась');login(page);expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#settingName')).to_have_value('Unsaved task name');assert sum(x==('PATCH','/api/projects/tasks-demo') for x in state['requests'])==1;page.screenshot(path=out/'settings_restored.png',animations='disabled');page.close();checks.append('expired settings retained and mutation not replayed')
        page,state=make('/projects/tasks-demo/spec');expect(page.locator('#contextDialog')).to_be_visible();page.locator('#updateSourceText').click();new_spec=spec.replace('version: 1.0.0','version: 1.1.0',1);state['cookie']='';page.locator('#specText').fill(new_spec);expect(page.locator('#loginReason')).to_contain_text('Сессия завершилась');login(page);expect(page.locator('#specText')).to_have_value(new_spec);expect(page.locator('#saveSpec')).to_be_enabled();assert ('POST','/api/projects/tasks-demo/spec') not in state['requests'];page.close();checks.append('spec update draft restored and revalidated')
        page,state=make('/projects/tasks-demo/import');expect(page.locator('#contextDialog')).to_be_visible();page.locator('#logSourceText').click();logs=json.dumps([{'request_id':'restore-test','timestamp':'2026-11-26T12:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':5}]);state['cookie']='';page.locator('#logText').fill(logs);expect(page.locator('#loginReason')).to_contain_text('Сессия завершилась');login(page);expect(page.locator('#logText')).to_have_value(logs);expect(page.locator('#commitImport')).to_be_enabled();assert ('POST','/api/projects/tasks-demo/logs/import') not in state['requests'];page.close();checks.append('import draft restored without committing')
        page,state=make('/');expect(page.locator('#projectSearch')).to_be_visible();before=state['requests'].count(('GET','/api/session'));page.evaluate('Date.now=()=>new Date().getTime()+310000');page.locator('#projectSearch').click();page.wait_for_function('document.querySelector("#application").hidden===false');page.wait_for_timeout(300);assert state['requests'].count(('GET','/api/session'))==before+1;page.locator('#projectSearch').fill('Tasks');page.wait_for_timeout(200);assert state['requests'].count(('GET','/api/session'))==before+1;page.close();checks.append('user activity refreshes session with throttling')
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real dispatch, isolated SQLite, simulated cookie transport'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');args=a.parse_args();main(args.output,args.chromium)

# Браузерная проверка главной страницы.
"""Браузерная регрессия главной страницы. Реальная диспетчеризация сервиса; изолированная SQLite.
Мост имитирует HTTP cookies, поскольку навигация браузера в CI ограничена.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api_autodoc.service import dispatch
from api_autodoc.config import Config, ROOT
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.platform import create_project, generate_project, update_spec, repo


def make_deps(path):
    cfg=Config(allow_offline_generation=True,admin_token='home-test-key', db_backend='sqlite', storage_backend='local', ai_api_key='', ai_folder_id='', platform_enabled=True)
    store=SQLiteStore(path/'db.sqlite'); store.seed()
    return cfg,store,LocalArtifacts(path/'artifacts'),AIDescriber()


def seed(deps):
    for ident,filename in [('products-demo','products.yaml'),('tasks-demo','tasks.yaml'),('autodoc-platform','platform.yaml')]:
        create_project(deps,{'yaml':(ROOT/'api'/filename).read_text(encoding='utf-8')},ident)
    generate_project(deps,'products-demo')
    generate_project(deps,'tasks-demo')
    update_spec(deps,'tasks-demo',{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8').replace('version: 1.0.0','version: 1.1.0',1)})
    # Однозначный порядок, даже если проекты созданы в одну секунду.
    from datetime import datetime, timezone, timedelta
    now=datetime.now(timezone.utc)
    r=repo(deps[1])
    for i,ident in enumerate(['products-demo','tasks-demo','autodoc-platform']):
        item=r.get('apis',ident);item['created_at']=(now-timedelta(days=3-i)).isoformat();item['updated_at']=(now+timedelta(seconds=5 if ident=='tasks-demo' else 1)).isoformat();r.transaction(lambda tx:tx.put('apis',ident,item))
    from api_autodoc.platform import ingest
    ingest(deps,'tasks-demo',[{'request_id':'home-log','timestamp':'2026-11-25T14:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':5}])


def main(out, chromium):
    out.mkdir(parents=True,exist_ok=True)
    checks=[]; errors=[]
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        base=Path(tmp); populated=make_deps(base/'populated'); seed(populated); empty=make_deps(base/'empty')
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def make(deps,width=1440,height=900,fail=False,wait=True):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1)
            page.on('pageerror',lambda e:errors.append(str(e)))
            session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)
            state={'cookie':session['headers']['Set-Cookie'].split(';')[0],'fail':fail}
            def call(source,path,method,body,headers):
                if state['fail'] and path=='/api/projects':return {'status':503,'body':json.dumps({'error':'Сервис временно недоступен'}),'headers':{'Content-Type':'application/json'}}
                r=dispatch(method,path,body,{**headers,'Cookie':state['cookie']},deps=deps)
                return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            markup=dispatch('GET','/',deps=deps)['body'];page.set_content(markup.replace('</head>',shim+'</head>'),wait_until='load')
            expect(page.locator('#application')).to_be_visible()
            if wait:expect(page.locator('#projectList')).to_have_attribute('aria-busy','false')
            return page,state
        page,state=make(populated)
        expect(page.locator('.home-card')).to_have_count(3)
        expect(page.locator('.home-state.current')).to_have_count(1);expect(page.locator('.home-state.stale')).to_have_count(1);expect(page.locator('.home-state.missing')).to_have_count(1)
        expect(page.locator('#projectCount')).to_have_text('3 API');expect(page.locator('#homeTotal')).to_have_text('3');expect(page.locator('#homeReady')).to_have_text('1');expect(page.locator('#homeStale')).to_have_text('1');expect(page.locator('.home-add')).to_have_attribute('href','/connect');expect(page.locator('#projectCleanup')).to_be_hidden()
        expect(page.locator('.home-card').filter(has_text='Tasks API').locator('.home-metric strong').nth(1)).to_have_text('1');expect(page.locator('.home-card').filter(has_text='Tasks API')).to_have_attribute('href','/projects/tasks-demo');expect(page.locator('.home-create')).to_have_attribute('href','/connect')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=out/'01_projects.png',animations='disabled');checks.append('real projects, three statuses, count and valid destinations')
        search=page.locator('#projectSearch');search.fill('  TASKS  ');expect(page.locator('.home-card')).to_have_count(1);expect(page.locator('#projectCount')).to_have_text('1 из 3 API');page.screenshot(path=out/'02_search.png',animations='disabled');checks.append('trimmed case-insensitive search')
        search.fill('несуществующий API');expect(page.locator('.home-empty h2')).to_have_text('Ничего не найдено');expect(page.locator('#projectCount')).to_have_text('0 из 3 API');page.screenshot(path=out/'03_no_results.png',animations='disabled');page.locator('.home-empty button').click();expect(search).to_be_focused();expect(page.locator('.home-card')).to_have_count(3);search.fill('Tasks');page.locator('#clearProjectSearch').click();expect(search).to_have_value('');checks.append('no results, both clear actions and focus recovery')
        search.focus();page.keyboard.press('Tab');expect(page.locator('#projectSort')).to_be_focused();page.keyboard.press('Tab');expect(page.locator('#homeGridView')).to_be_focused();page.keyboard.press('Tab');expect(page.locator('#homeListView')).to_be_focused();page.keyboard.press('Tab');expect(page.locator('.home-card').first).to_be_focused();checks.append('keyboard card navigation')
        page.locator('#projectSort').select_option('name');names=page.locator('.home-card h2').all_text_contents();assert names==['Folio API','Products Demo API','Tasks API'],names
        page.locator('#homeListView').click();expect(page.locator('.home-list-mode')).to_be_visible();expect(page.locator('.home-add')).to_have_attribute('href','/connect');page.screenshot(path=out/'08_list.png',animations='disabled');checks.append('name sort, list mode and add tile visibility')
        page.locator('#projectSort').select_option('created');expect(page.locator('.home-card').first).to_contain_text('Folio API');page.locator('#projectSort').select_option('updated');expect(page.locator('.home-card').first).to_contain_text('Tasks API');checks.append('updated and created sort')
        menu=page.locator('.home-project').filter(has_text='Tasks API').locator('.home-menu');menu.locator('summary').click();expect(menu.locator('a').first).to_have_attribute('href','/projects/tasks-demo#overview/settings');expect(menu.locator('a').nth(1)).to_have_attribute('href','/projects/tasks-demo#overview/runs');page.screenshot(path=out/'09_menu.png',animations='disabled');page.keyboard.press('Escape');expect(menu.locator('summary')).to_be_focused();assert not menu.evaluate('e=>e.open');menu.locator('summary').click();menu.locator('.home-remove').click();expect(page.locator('#deleteDialog')).to_be_visible();expect(page.locator('#commitDelete')).to_be_disabled();page.locator('#cancelDelete').click();expect(page.locator('#deleteDialog')).to_be_hidden();checks.append('quick actions and guarded deletion')
        page.locator('#homeGridView').click();expect(page.locator('.home-add')).to_be_visible();search.fill('внешнего API задач');expect(page.locator('.home-card')).to_have_count(1);expect(page.locator('.home-card')).to_contain_text('Tasks API');checks.append('description search');page.close()
        page,_=make(empty);expect(page.locator('.home-empty h2')).to_have_text('Добавьте первый API');expect(page.locator('#projectTools')).to_be_hidden();expect(page.locator('.home-create')).to_be_hidden();page.screenshot(path=out/'04_empty.png',animations='disabled');checks.append('true empty database, no unnecessary search');page.close()
        page,state=make(populated,fail=True);expect(page.locator('#retryLoad')).to_be_visible();expect(page.locator('#projectTools')).to_be_hidden();state['fail']=False;page.locator('#retryLoad').click();expect(page.locator('.home-card')).to_have_count(3);expect(page.locator('#message')).to_be_empty();checks.append('failed list request and recovery');page.close()
        for width,height in [(1024,768),(390,844),(320,568)]:
            page,_=make(populated,width,height);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');expect(page.locator('.home-card')).to_have_count(3)
            if width==390:page.screenshot(path=out/'05_mobile.png',full_page=True,animations='disabled')
            if width==1024:page.screenshot(path=out/'06_tablet.png',animations='disabled')
            page.locator('#homeListView').click();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=out/f'list_{width}.png',animations='disabled',full_page=True);checks.append(f'{width}px grid and list without overflow');page.close()
        # Старый архив показывается только в режиме обслуживания, а не обычной карточкой.
        old=create_project(populated,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8'),'name':'Старый проект'},'old-project')
        r=repo(populated[1]); item=r.get('apis','old-project');item['status']='archived';r.transaction(lambda tx:tx.put('apis','old-project',item))
        page,_=make(populated);expect(page.locator('.home-card')).to_have_count(3);expect(page.locator('#projectCleanup')).to_be_visible();expect(page.locator('#cleanupList')).to_contain_text('Старый проект');page.locator('#cleanupList button').click();expect(page.locator('#deleteDialog')).to_be_visible();page.locator('#cancelDelete').click();expect(page.locator('#deleteDialog')).to_be_hidden();page.screenshot(path=out/'07_cleanup.png',animations='disabled');checks.append('legacy archive maintenance and safe cancellation');page.close()
        single=make_deps(base/'single');create_project(single,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')},'tasks-single')
        page,_=make(single);expect(page.locator('.home-card')).to_have_count(1);expect(page.locator('.home-add')).to_be_visible();page.screenshot(path=out/'10_single.png',animations='disabled');page.locator('.home-menu summary').click();page.locator('.home-remove').click();page.locator('#deleteConfirm').fill('Tasks API');expect(page.locator('#commitDelete')).to_be_enabled();page.locator('#commitDelete').click();expect(page.locator('.home-empty h2')).to_have_text('Добавьте первый API');expect(page.locator('#homeOverview')).to_be_hidden();assert repo(single[1]).get('apis','tasks-single')['status']=='deleted';checks.append('single project and confirmed deletion updates overview');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real service dispatch, isolated local storage, simulated HTTP cookies'},ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage7-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');args=parser.parse_args();main(args.output,args.chromium)

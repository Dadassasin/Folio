# Браузерная проверка диалогов.
"""Регрессия диалогов: реальная локальная диспетчеризация, изолированная SQLite и браузерный интерфейс."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,ingest,repo
from api_autodoc.config import ROOT
from check_folio_generation_browser import MeteredAI
from dataclasses import replace

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));spec=(ROOT/'api/tasks.yaml').read_text(encoding="utf-8");create_project(deps,{'yaml':spec,'capture_bodies':True,'body_fields':['id','title']},'tasks-demo');generate_project(deps,'tasks-demo')
        row={'request_id':'dialog-record','timestamp':'2026-11-25T14:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':16,'response_body':{'id':42,'title':'Review API contract'}};ingest(deps,'tasks-demo',[row]);session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox']);state={'fail':False}
        def make(width=1440,height=1000,view='logs'):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1);page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                if state['fail'] and method=='PATCH':return {'status':503,'body':json.dumps({'error':'Ошибка сохранения'}),'headers':{'Content-Type':'application/json'}}
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            path='/projects/tasks-demo'+('/logs' if view=='logs' else '');page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000);return page
        def shot(page,name):page.screenshot(path=out/name,animations='disabled')
        def open_context(page,key,title):
            if key=='import':page.locator('#activityRecords a[href="#import"]').click()
            else:page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#'+key+'"]').click()
            expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#contextHeading')).to_have_text(title);expect(page.locator('[data-tab="logs"]')).to_have_attribute('aria-current','page')
        def close_context(page):
            page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('[data-tab="logs"]')).to_have_attribute('aria-current','page')
        page=make();open_context(page,'settings','Настройки API');shot(page,'01_settings.png');page.locator('#settingName').fill('Draft');page.locator('#captureBodies').uncheck();expect(page.locator('#bodyFieldsGroup')).to_be_hidden();page.locator('[data-panel=settings] [data-close-context]').click();expect(page.locator('#contextDialog')).to_be_hidden();open_context(page,'settings','Настройки API');expect(page.locator('#settingName')).to_have_value('Tasks API');expect(page.locator('#captureBodies')).to_be_checked();checks.append('settings cancel restores draft, switch, activity retained')
        state['fail']=True;page.locator('#settingsForm button[type=submit]').click();expect(page.locator('#settingNameError')).to_contain_text('Ошибка сохранения');state['fail']=False;page.locator('#settingsForm button[type=submit]').click();expect(page.locator('#contextDialog')).to_be_hidden();checks.append('settings failure and successful save')
        open_context(page,'settings','Настройки API');page.locator('#openDelete').click();expect(page.locator('#deleteDialog')).to_be_visible();expect(page.locator('#commitDelete')).to_be_disabled();shot(page,'02_delete.png');page.locator('#deleteConfirm').fill('Tasks API');expect(page.locator('#commitDelete')).to_be_enabled();page.locator('#cancelDelete').click();expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#openDelete')).to_be_focused();close_context(page);checks.append('nested deletion confirmation and focus restoration')
        open_context(page,'spec','Обновить OpenAPI');shot(page,'03_openapi.png');page.locator('#specFile').set_input_files({'name':'tasks.yaml','mimeType':'text/yaml','buffer':spec.replace('version: 1.0.0','version: 1.1.0').encode()});expect(page.locator('#saveSpec')).to_be_enabled();shot(page,'04_spec_validated.png');page.locator('#specFile').set_input_files({'name':'too-big.yaml','mimeType':'text/yaml','buffer':b'a'*2000001});expect(page.locator('#saveSpec')).to_be_disabled();expect(page.locator('#contextMessage')).to_contain_text('2 МБ');close_context(page);checks.append('spec validation and invalid replacement blocks save')
        open_context(page,'import','Импорт запросов');shot(page,'05_import.png');new=dict(row,request_id='dialog-record-2');page.locator('#logFile').set_input_files({'name':'requests.json','mimeType':'application/json','buffer':json.dumps([new]).encode()});expect(page.locator('#commitImport')).to_be_enabled();shot(page,'06_import_validated.png');page.locator('#commitImport').click();expect(page.locator('#importResult .import-metrics strong').first).to_have_text('1');close_context(page);expect(page.locator('.activity-table tbody tr')).to_have_count(2);checks.append('import actual file, auto validation and persistence')
        open_context(page,'import','Импорт запросов');page.locator('#logSourceText').click();page.locator('#logText').fill('broken');expect(page.locator('#logTextError')).to_be_visible();page.locator('#logSourceFile').click();page.locator('#logSourceText').click();expect(page.locator('#logText')).to_have_value('broken');close_context(page);checks.append('import text error and retained draft')
        open_context(page,'integration','Сбор запросов');shot(page,'07_integration.png');page.locator('#rotateKey').click();expect(page.locator('#rotateConfirm')).to_be_visible();shot(page,'08_key_confirmation.png');page.locator('#cancelRotate').click();expect(page.locator('#rotateConfirm')).to_be_hidden();page.locator('#rotateKey').click();page.locator('#confirmRotate').click();expect(page.locator('#copyIngestKey')).to_be_visible();close_context(page);checks.append('inline key rotation confirmation and issuance')
        page.locator('.activity-table button').first.click();expect(page.locator('#requestDialog')).to_be_visible();shot(page,'09_request.png');page.locator('#doneRequest').click();expect(page.locator('#requestDialog')).to_be_hidden();checks.append('request dialog shared footer')
        page.close();
        def unlock(tx):
            row=tx.get('apis','tasks-demo');row['last_generation_at']=0;tx.put('apis','tasks-demo',row)
        repo(deps[1]).transaction(unlock);deps=(replace(deps[0],allow_offline_generation=False),*deps[1:3],MeteredAI());page=make(view='overview');page.locator('#generate').click();expect(page.locator('#generationDialog')).to_be_visible();shot(page,'10_generation.png');expect(page.locator('#generationStateTitle')).to_have_text('Документация готова',timeout=15000);shot(page,'11_generated.png');page.locator('#dismissGeneration').click();expect(page.locator('#generationDialog')).to_be_hidden();checks.append('generation real job and close');page.close()
        for width in [390,320]:
            page=make(width,844);open_context(page,'settings','Настройки API');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth && document.querySelector("#contextDialog").scrollWidth<=document.querySelector("#contextDialog").clientWidth+1');shot(page,f'12_mobile_{width}.png');close_context(page);page.close();checks.append(f'{width}px dialog without horizontal overflow')
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real local Python dispatch and SQLite; simulated HTTP cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage11-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');a=parser.parse_args();main(a.output,a.chromium)

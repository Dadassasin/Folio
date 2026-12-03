# Браузерная проверка состояний интерфейса и сессий.
"""Этап 14: гонки, восстановление, истечение сессии. Изолированная БД и реальная диспетчеризация."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,ingest
from api_autodoc.config import ROOT

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));spec=(ROOT/'api/tasks.yaml').read_text(encoding="utf-8");create_project(deps,{'yaml':spec,'capture_bodies':True,'body_fields':['id']},'tasks-demo');generate_project(deps,'tasks-demo')
        ingest(deps,'tasks-demo',[{'request_id':'race-test','timestamp':'2026-11-25T14:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':12,'response_body':{'id':42}}])
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def make(view='logs'):
            state={'fail':False,'expired':False,'spec_calls':0,'slow':False}
            page=browser.new_page(viewport={'width':1440,'height':1000});page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                if state['fail'] and method=='GET' and path.endswith('/logs'):return {'status':503,'body':'{"error":"Unavailable"}','headers':{'Content-Type':'application/json'}}
                if path.endswith('/spec/preview'):state['spec_calls']+=1
                r=dispatch(method,path,body,{**headers,'Cookie':'' if state['expired'] else cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="""<script>window.delayGenerate=false;window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});if(path.endsWith('/spec/preview')&&o.body.includes('Slow API'))await new Promise(r=>setTimeout(r,900));if(path.endsWith('/generate')&&window.delayGenerate)await new Promise(r=>setTimeout(r,900));return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            path='/projects/tasks-demo'+('/logs' if view=='logs' else '');page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000);expect(page.locator('#proxyTarget')).to_have_value('',timeout=15000);expect(page.locator('.activity-table tbody tr')).to_have_count(1);return page,state
        def open_spec(page):
            page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#spec"]').click();expect(page.locator('#contextDialog')).to_be_visible()
        def upload(page,name,content):page.locator('#specFile').set_input_files({'name':name,'mimeType':'text/yaml','buffer':content.encode()})
        page,state=make();open_spec(page)
        upload(page,'slow.yaml',spec.replace('Tasks API','Slow API').replace('version: 1.0.0','version: 2.0.0'));expect(page.locator('#previewSpec')).to_be_disabled()
        upload(page,'fast.yaml',spec.replace('version: 1.0.0','version: 3.0.0'));expect(page.locator('#saveSpec')).to_be_enabled();expect(page.locator('#specComparison')).to_contain_text('3.0.0');page.wait_for_timeout(1000);expect(page.locator('#specComparison')).to_contain_text('3.0.0');assert state['spec_calls']==2;checks.append('replacement file wins against delayed prior validation');page.screenshot(path=out/'01_latest_spec.png',animations='disabled')
        upload(page,'wrong.txt',spec);expect(page.locator('#saveSpec')).to_be_disabled();expect(page.locator('#contextMessage')).to_contain_text('YAML или JSON');checks.append('invalid file extension blocks saving');page.screenshot(path=out/'02_invalid_spec.png',animations='disabled')
        upload(page,'correct.yaml',spec);expect(page.locator('#saveSpec')).to_be_enabled();expect(page.locator('#contextMessage')).to_be_empty();checks.append('correct replacement clears old error');page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden();page.close()
        page,state=make();state['fail']=True;page.locator('#refreshActivity').click();expect(page.locator('#message')).to_contain_text('Часть данных');state['fail']=False;page.locator('#refreshActivity').click();expect(page.locator('.activity-table tbody tr')).to_have_count(1);expect(page.locator('#message')).to_be_empty();expect(page.locator('#retryLoad')).to_be_hidden();checks.append('partial load recovery removes obsolete error');page.screenshot(path=out/'03_recovered_activity.png',animations='disabled')
        page.locator('.activity-table button').first.click();expect(page.locator('#requestDialog')).to_be_visible();state['expired']=True
        # Обновление, уже ожидающее при открытии записи, эквивалентно запросу по таймеру.
        page.evaluate('document.querySelector("#refreshActivity").click()');expect(page.locator('#loginForm')).to_be_visible();expect(page.locator('#requestDialog')).to_be_hidden();expect(page.locator('#application')).to_be_hidden();expect(page.locator('#requestDetails')).to_be_empty();expect(page.locator('#loginReason')).to_contain_text('Сессия завершилась');checks.append('expired session closes request dialog and clears request details');page.screenshot(path=out/'04_session_expired.png',animations='disabled');page.close()
        page,state=make('overview');page.evaluate('window.delayGenerate=true');page.locator('#generate').click();expect(page.locator('#generationDialog')).to_be_visible();expect(page.locator('#generationStateTitle')).to_have_text('Подготовка документации');page.locator('#closeGeneration').click();expect(page.locator('#generationDialog')).to_be_hidden();page.wait_for_timeout(1100);expect(page.locator('#generationDialog')).to_be_hidden();checks.append('late generation response cannot reopen dismissed dialog');page.screenshot(path=out/'05_generation_dismissed.png',animations='disabled');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'isolated local SQLite and Python dispatch; simulated browser cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,default=Path('docs/stage14-screens'));a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

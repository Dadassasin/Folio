# Браузерная проверка сортировки, импорта и обновления активности.
"""Этап 5: реальная диспетчеризация и SQLite для пагинации, сортировки, автообновления, импорта и копирования."""
import argparse,json,tempfile,sys,re
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,ingest
from api_autodoc.config import ROOT

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    def record(i,**kw):
        return dict(request_id=f'stage5-{i}',timestamp=f'2026-11-25T14:{i%60:02}:00Z',method='GET',path='/tasks',status_code=200,duration_ms=i,**kw)
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));spec=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8');create_project(deps,{'yaml':spec,'capture_bodies':True},'tasks-demo');assert ingest(deps,'tasks-demo',[record(i) for i in range(31)])['imported']==31
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def page_for(path,width=1440,height=900):
            page=browser.new_page(viewport={'width':width,'height':height},timezone_id='Europe/Moscow',reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.copied=t}}});</script>"""
            page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');return page
        def shot(page,name):page.screenshot(path=out/name,animations='disabled')
        page=page_for('/projects/tasks-demo/logs');rows=page.locator('.activity-table tbody tr');expect(rows).to_have_count(25);expect(page.locator('#logPage')).to_have_text('1 из 2');expect(rows.first).to_contain_text('17:30:00');page.locator('#logNext').click();expect(rows).to_have_count(6);expect(page.locator('#logPage')).to_have_text('2 из 2');shot(page,'01_page2.png');checks.append('25-record pages and local time')
        page.locator('#logSort').select_option('old');expect(rows.first).to_contain_text('17:00:00');page.locator('#logSort').select_option('slow');expect(rows.first).to_contain_text('17:30:00');checks.append('sort and reset page')
        page.locator('#logMethod').select_option('GET');page.locator('#logSearch').fill('/tasks');page.locator('#logSearch').blur();assert ingest(deps,'tasks-demo',[record(31)])['imported']==1
        # Ожидаем фактический интервал, не запускаем обновление вручную.
        expect(page.locator('#activityMetrics .activity-metric strong').first).to_have_text('32',timeout=22000);expect(page.locator('#logSearch')).to_have_value('/tasks');expect(page.locator('#logMethod')).to_have_value('GET');expect(rows.first).to_contain_text('17:31:00');checks.append('automatic refresh retains filters and sorting')
        rows.first.locator('td').nth(2).click();expect(page.locator('#requestDialog')).to_be_visible();expect(page.locator('.request-id-line code')).to_have_text('stage5-31');page.locator('.request-id-line button').click();assert page.evaluate('window.copied')=='stage5-31';page.locator('#doneRequest').click();expect(page.locator('#requestDialog')).to_be_hidden();checks.append('whole row and request identifier copy')
        def open_import():
            page.evaluate('location.hash="logs/import"');expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#logUpload')).to_be_visible()
        open_import();row=record(32);row['method']='POST';row['status_code']=201;row['request_body']={'title':'<script>alert(1)</script>'};row['response_body']={'id':'safe-id','title':'New task','completed':False};page.locator('#logFile').set_input_files({'name':'logs.json','mimeType':'application/json','buffer':json.dumps([row]).encode()});expect(page.locator('#commitImport')).to_be_enabled();expect(page.locator('#previewLogs')).to_be_hidden();expect(page.locator('#logFileInfo')).to_be_visible();expect(page.locator('#chooseLogFile')).to_have_text('Заменить');shot(page,'02_import_preview.png');page.locator('#commitImport').click();expect(page.locator('#importResult .import-metrics strong').first).to_have_text('1');expect(page.locator('#logUpload')).to_be_hidden();shot(page,'03_import_done.png');checks.append('file card, automatic preview, import result')
        page.locator('#importAgain').click();expect(page.locator('#logUploadPrompt')).to_be_visible();page.locator('#logSourceText').click();page.locator('#logText').fill(json.dumps([row]));expect(page.locator('#importPreview .import-metrics strong').nth(1)).to_have_text('1');expect(page.locator('#commitImport')).to_be_disabled();page.locator('#logText').fill('broken');expect(page.locator('#logTextError')).to_be_visible();expect(page.locator('#previewLogs')).to_be_visible();page.locator('#logText').fill(json.dumps([record(33)]));expect(page.locator('#commitImport')).to_be_enabled();checks.append('import again, automatic text validation, duplicates, invalid recovery')
        page.locator('#commitImport').click();expect(page.locator('#importResult .import-metrics strong').first).to_have_text('1');page.locator('[data-panel=import] [data-dialog-result-actions] [data-close-context]').click();expect(page.locator('#contextDialog')).to_be_hidden();page.locator('#clearLogFilters').click();page.locator('#logMethod').select_option('POST');expect(rows).to_have_count(1);rows.first.locator('button').focus();page.keyboard.press('Enter');expect(page.locator('#requestDialog')).to_be_visible();expect(page.locator('#requestDialog .folio-code-block')).to_have_count(2);assert page.locator('#requestDialog script').count()==0;pre=page.locator('#requestDialog .folio-code-block pre').first;raw=pre.inner_text();page.locator('#requestDialog .folio-code-copy').first.click();assert page.evaluate('window.copied')==raw;assert json.loads(raw)['title']=='<script>alert(1)</script>';shot(page,'04_code_copy.png');checks.append('keyboard open, safe JSON highlighting, exact copied content');page.close()
        page=page_for('/help/import',390,740);expect(page.locator('#helpArticle .folio-code-block')).to_have_count(2);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('.folio-code-copy').first.click();assert json.loads(page.evaluate('window.copied'))['method']=='GET';shot(page,'05_help_mobile.png');checks.append('shared code component in help');page.close();browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real dispatch and SQLite; clipboard stub'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

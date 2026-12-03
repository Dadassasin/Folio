# Браузерная проверка журнала активности.
"""Браузерная регрессия активности с реальной локальной диспетчеризацией и изолированными данными."""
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
        deps=make_deps(Path(tmp));spec=(ROOT/'api/tasks.yaml').read_text(encoding="utf-8");create_project(deps,{'yaml':spec,'capture_bodies':True,'body_fields':['id','title','completed']},'tasks-demo');create_project(deps,{'yaml':spec,'name':'Empty API'},'empty-demo')
        rows=[]
        for i,(method,path,status,ms) in enumerate([('GET','/tasks',200,12),('POST','/tasks',201,34),('GET','/tasks/42',200,18),('PATCH','/tasks/42',200,26),('DELETE','/tasks/42',204,16),('GET','/tasks/999',404,11),('GET','/legacy',503,58),('GET','/tasks',200,21)]):
            row={'request_id':f'activity-{i}','timestamp':f'2026-11-25T14:{10+i:02}:00Z','method':method,'path':path,'status_code':status,'duration_ms':ms,'response_body':{'id':42,'title':'Review API contract','completed':False} if status!=204 else None}
            if method=='POST':row['request_body']={'title':'Review API contract','password':'never-show'}
            rows.append(row)
        assert ingest(deps,'tasks-demo',rows)['imported']==8
        generate_project(deps,'tasks-demo');session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox']);state={'fail':False}
        def make(ident='tasks-demo',width=1440,height=1000):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1);page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                if state['fail'] and path.split('?')[0].endswith('/logs') and method=='GET':return {'status':503,'body':json.dumps({'error':'Unavailable'}),'headers':{'Content-Type':'application/json'}}
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            page.set_content(dispatch('GET','/projects/'+ident+'/logs',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('.folio-activity')).to_be_visible(timeout=15000);return page
        def shot(page,name):page.screenshot(path=out/name,animations='disabled',full_page=name in ('01_activity.png','05_unmatched.png','07_mobile.png'))
        page=make();expect(page.locator('.activity-table tbody tr')).to_have_count(8);expect(page.locator('#activityMetrics')).to_contain_text('25%');expect(page.locator('#unknownCount')).to_have_text('1');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');shot(page,'01_activity.png');checks.append('all requests including unmatched, true error rate')
        page.locator('#logSearch').fill('  /TASKS/42  ');expect(page.locator('.activity-table tbody tr')).to_have_count(3);page.locator('#logMethod').select_option('PATCH');expect(page.locator('.activity-table tbody tr')).to_have_count(1);shot(page,'02_filters.png');checks.append('combined search and method filters')
        page.locator('#clearLogFilters').click();expect(page.locator('#logSearch')).to_be_focused();page.locator('#logStatus').select_option('5');expect(page.locator('.activity-table tbody tr')).to_have_count(1);expect(page.locator('.activity-table')).to_contain_text('/legacy');checks.append('status filters and reset')
        page.locator('#clearLogFilters').click();page.locator('#logSearch').fill('absent');expect(page.locator('#logs')).to_contain_text('Нет запросов');shot(page,'03_no_results.png');page.locator('#clearLogFilters').click();checks.append('empty search')
        page.locator('#toggleLogDates').click();expect(page.locator('#logDates')).to_be_visible();page.locator('#logFrom').fill('2026-11-26T12:00');page.locator('#logTo').fill('2026-11-25T12:00');expect(page.locator('#logLimit')).to_contain_text('Начало периода');page.locator('#clearLogFilters').click();page.locator('#toggleLogDates').click();checks.append('date range validation')
        b=page.locator('.activity-table tr').filter(has_text='POST').locator('button');b.click();expect(page.locator('#requestDialog')).to_be_visible();expect(page.locator('#requestDetails')).to_contain_text('Review API contract');assert 'never-show' not in page.locator('#requestDetails').inner_text();copy=page.locator('#requestDialog .request-body button').first;copy.click();expect(copy).to_have_text(__import__('re').compile('Скопировано|Выделено'));shot(page,'04_request.png');page.keyboard.press('Escape');expect(page.locator('#requestDialog')).to_be_hidden();expect(b).to_be_focused();checks.append('record, masked data, Escape, restored focus')
        page.locator('#unknownRoutesSection summary').click();expect(page.locator('#unknownRoutes')).to_be_visible();shot(page,'05_unmatched.png');checks.append('actual unknown routes only');page.locator('#unknownRoutesSection summary').click()
        page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#integration"]').click();expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('[data-tab="logs"]')).to_have_attribute('aria-current','page');page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden();checks.append('connection settings preserve tab')
        state['fail']=True;page.locator('#refreshActivity').click();expect(page.locator('#logs')).to_contain_text('Не удалось');state['fail']=False;page.locator('#refreshActivity').click();expect(page.locator('.activity-table tbody tr')).to_have_count(8);checks.append('failed refresh and recovery');page.close()
        page=make('empty-demo');expect(page.locator('#activityEmpty')).to_be_visible();expect(page.locator('#activitySummary')).to_be_hidden();expect(page.locator('#unknownRoutesSection')).to_be_hidden();shot(page,'06_empty.png');checks.append('empty project state');page.close()
        for width in [390,320,1024]:
            page=make(width=width,height=844);expect(page.locator('.activity-table tbody tr')).to_have_count(8);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');
            if width==390:shot(page,'07_mobile.png');page.locator('.activity-table button').first.click();expect(page.locator('#requestDialog')).to_be_visible();shot(page,'08_mobile_request.png')
            checks.append(str(width)+'px without overflow');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real Python dispatch and SQLite, simulated cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage10-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');a=parser.parse_args();main(a.output,a.chromium)

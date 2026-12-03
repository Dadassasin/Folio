# Браузерная проверка результатов проверки контракта.
"""Браузерная проверка результатов контракта с реальной диспетчеризацией и SQLite."""
import argparse,sys,tempfile,json
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,ingest

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);errors=[];checks=[]
    spec={'openapi':'3.0.3','info':{'title':'Tasks API','version':'1.0.0'},'paths':{'/tasks/{id}':{'get':{'responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'type':'object','required':['completed'],'properties':{'completed':{'type':'boolean'}},'additionalProperties':False}}}}}}}}}
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));create_project(deps,{'spec':spec,'capture_bodies':True},'tasks-demo')
        rows=[dict(request_id=k,timestamp='2026-11-25T14:00:00Z',method='GET',path='/tasks/42',status_code=200,duration_ms=20,response_body=v) for k,v in [('bad',{'completed':'yes'}),('good',{'completed':True})]]
        assert ingest(deps,'tasks-demo',rows)['imported']==2
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        for width in (1440,390):
            page=browser.new_page(viewport={'width':width,'height':900});page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            page.set_content(dispatch('GET','/projects/tasks-demo/logs',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load')
            summary=page.locator('summary').filter(has_text='Соответствие OpenAPI');expect(summary).to_be_visible();summary.click();expect(page.locator('#contractFindingsTable')).to_contain_text('Несовпадение типа');expect(page.locator('#contractFindingsTable')).to_contain_text('$.completed');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            page.screenshot(path=out/f'{width}_summary.png',full_page=True);checks.append(f'contract summary {width}px')
            page.locator('#logSearch').fill('bad');expect(page.locator('.activity-table tbody tr')).to_have_count(1);page.locator('.activity-table tbody tr button').click();expect(page.locator('#requestDetails')).to_contain_text('Несовпадение типа');expect(page.locator('#requestDetails')).to_contain_text('$.completed');assert '"yes"' not in page.locator('#requestDetails').inner_text();page.screenshot(path=out/f'{width}_detail.png');checks.append(f'filtered request details {width}px');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real dispatch/SQLite; browser fetch shim'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--chromium',default='/usr/bin/chromium');a=p.parse_args();main(a.output,a.chromium)

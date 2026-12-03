# Браузерная проверка компоновки диалогов.
"""Этап 2: измерение компоновки нативных диалогов на реальных страницах с локальной диспетчеризацией."""
import argparse,json,tempfile,sys
from pathlib import Path
from dataclasses import replace
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from check_folio_generation_browser import MeteredAI
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,ingest,repo
from api_autodoc.config import ROOT

MEASURE='''d=>{const body=d.querySelector('.folio-dialog-body'),head=d.querySelector('.folio-dialog-head'),foot=[...d.querySelectorAll('.folio-dialog-actions')].find(n=>n.getClientRects().length);const rect=n=>{const r=n.getBoundingClientRect();return {top:r.top,bottom:r.bottom,left:r.left,right:r.right,height:r.height}};const before=[rect(head),rect(foot)],b=rect(body);const prev=body.scrollTop;body.scrollTop=body.scrollHeight;const after=[rect(head),rect(foot)];return {dialog:rect(d),body:b,head:before[0],footer:before[1],fixed:before.every((r,i)=>Math.abs(r.top-after[i].top)<1&&Math.abs(r.bottom-after[i].bottom)<1),scroll:body.scrollTop,scrollRange:body.scrollHeight-body.clientHeight,outerScroll:(d.scrollTop=d.scrollHeight,d.scrollTop),outerWidth:d.scrollWidth-d.clientWidth,viewport:[innerWidth,innerHeight],previous:prev};}'''

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        base=make_deps(Path(tmp));spec=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8');create_project(base,{'yaml':spec,'capture_bodies':True,'body_fields':['id','title']},'tasks-demo');generate_project(base,'tasks-demo')
        ingest(base,'tasks-demo',[{'request_id':'layout-1','timestamp':'2026-11-25T14:00:00Z','method':'POST','path':'/tasks','status_code':201,'duration_ms':16,'request_body':{'title':'Review API contract'},'response_body':{'id':42,'title':'Long response '+('example '*140)}}])
        deps=(replace(base[0],allow_offline_generation=False),*base[1:3],MeteredAI());cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def make(w,h,view='logs'):
            page=browser.new_page(viewport={'width':w,'height':h},reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
            path='/projects/tasks-demo'+('/logs' if view=='logs' else '');page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000);return page
        def open_context(page,key):
            page.evaluate('(key)=>location.hash="logs/"+key',key);expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#contextDialog [data-panel='+key+']')).to_be_visible()
        def measure(page,ident,name):
            d=page.locator('#'+ident);expect(d).to_be_visible();page.wait_for_timeout(50);m=d.evaluate(MEASURE);w,h=m['viewport'];r=m['dialog'];assert r['top']>=-1 and r['bottom']<=h+1 and r['left']>=-1 and r['right']<=w+1,m;assert m['fixed'] and m['outerScroll']<=1 and m['outerWidth']<=1,m;assert m['head']['bottom']<=m['body']['top']+1 and m['body']['bottom']<=m['footer']['top']+1 and m['footer']['bottom']<=r['bottom']+1,m
            assert m['body']['height']>0,m
            if m['scrollRange']>2:assert m['scroll']>=m['scrollRange']-1,m
            checks.append({'name':name,'viewport':[w,h],'measurements':m});page.screenshot(path=out/f'{w}x{h}_{name}.png',animations='disabled')
        def close(page,ident):page.keyboard.press('Escape');expect(page.locator('#'+ident)).to_be_hidden()
        for w,h in [(1440,560),(390,600),(740,340),(320,480)]:
            page=make(w,h)
            open_context(page,'spec');page.locator('#contextDialog [data-panel=spec] details').evaluate_all('(nodes)=>nodes.forEach(d=>d.open=true)');measure(page,'contextDialog','spec_expanded');close(page,'contextDialog')
            open_context(page,'integration');page.locator('#contextDialog [data-panel=integration] details').evaluate_all('(nodes)=>nodes.forEach(d=>d.open=true)');page.locator('#rotateKey').click();measure(page,'contextDialog','proxy_expanded');close(page,'contextDialog')
            open_context(page,'settings');page.locator('#captureBodies').check();page.locator('#bodyFieldsGroup').evaluate('d=>d.open=true');measure(page,'contextDialog','settings_expanded');page.locator('#openDelete').click();measure(page,'deleteDialog','delete_nested');page.locator('#cancelDelete').click();expect(page.locator('#openDelete')).to_be_focused();close(page,'contextDialog')
            open_context(page,'import');page.locator('#logSourceText').click();measure(page,'contextDialog','import_text');close(page,'contextDialog')
            open_context(page,'runs');expect(page.locator('#runs .run-row').first).to_be_visible();page.locator('#runs button').first.click();expect(page.locator('#runDetails')).to_be_visible();measure(page,'contextDialog','history_details');close(page,'contextDialog')
            page.locator('.activity-table button').first.click();expect(page.locator('#requestDetails .request-id-line')).to_be_visible();measure(page,'requestDialog','request_details');close(page,'requestDialog');page.close()
            def unlock(tx):
                row=tx.get('apis','tasks-demo');row['last_generation_at']=0;tx.put('apis','tasks-demo',row)
            repo(deps[1]).transaction(unlock);page=make(w,h,'overview');page.locator('#generate').click();expect(page.locator('#generationDialog')).to_be_visible();measure(page,'generationDialog','generation');expect(page.locator('#generationStateTitle')).to_have_text('Документация готова',timeout=15000);expect(page.locator('#documentActions')).to_be_visible();close(page,'generationDialog');page.close()
        page=make(390,600);open_context(page,'import');row={'request_id':'layout-import','timestamp':'2026-11-25T14:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':16};page.locator('#logSourceFile').click();page.locator('#logFile').set_input_files({'name':'logs.json','mimeType':'application/json','buffer':json.dumps([row]).encode()});expect(page.locator('#commitImport')).to_be_enabled();page.locator('#commitImport').click();expect(page.locator('#importResult .import-metrics strong').first).to_have_text('1');expect(page.locator('#commitImport')).to_be_hidden();expect(page.locator('[data-panel=import] [data-dialog-result-actions] button[data-close-context]')).to_be_focused();measure(page,'contextDialog','import_success');page.locator('[data-panel=import] [data-dialog-result-actions] button[data-close-context]').click();expect(page.locator('#contextDialog')).to_be_hidden();open_context(page,'import');expect(page.locator('#logUpload')).to_be_visible();close(page,'contextDialog')
        open_context(page,'spec');page.locator('#specFile').set_input_files({'name':'tasks-new.yaml','mimeType':'text/yaml','buffer':spec.replace('version: 1.0.0','version: 1.1.0').encode()});expect(page.locator('#saveSpec')).to_be_enabled();page.locator('#saveSpec').click();expect(page.locator('#specSavedResult')).to_be_visible();expect(page.locator('#saveSpec')).to_be_hidden();measure(page,'contextDialog','spec_success');page.locator('[data-panel=spec] [data-dialog-result-actions] button[data-close-context]').click();expect(page.locator('#contextDialog')).to_be_hidden();open_context(page,'spec');expect(page.locator('#currentSpecSummary')).to_have_text('Версия 1.1.0');page.locator('#specFile').set_input_files({'name':'tasks-v3.yaml','mimeType':'text/yaml','buffer':spec.replace('version: 1.0.0','version: 1.2.0').encode()});expect(page.locator('#saveSpec')).to_be_enabled();page.locator('#saveSpec').click();expect(page.locator('#generateAfterSpec')).to_be_enabled();page.locator('#generateAfterSpec').click();expect(page.locator('#generationDialog')).to_be_visible();expect(page.locator('#contextDialog')).to_be_hidden();measure(page,'generationDialog','generation_after_spec');close(page,'generationDialog');page.close();browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'count':len(checks),'page_errors':errors,'transport':'local dispatch, isolated SQLite, simulated AI'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

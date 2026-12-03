# Браузерная проверка адаптивности.
"""Проверка адаптивности, реальная локальная диспетчеризация, изолированная SQLite и имитация касаний."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,ingest
from api_autodoc.config import ROOT

SIZES=[(320,568),(390,844),(430,932),(568,320),(768,1024),(1024,768)]

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True); results=[]; errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));spec=(ROOT/'api/tasks-with-files.yaml').read_text(encoding="utf-8");create_project(deps,{'yaml':spec,'capture_bodies':True,'body_fields':['id','title']},'tasks-demo');ingest(deps,'tasks-demo',[{'request_id':'mobile-1','timestamp':'2026-11-25T14:00:00Z','method':'POST','path':'/tasks','status_code':201,'duration_ms':18,'request_body':{'title':'Review API'},'response_body':{'id':42,'title':'Review API'}},{'request_id':'mobile-2','timestamp':'2026-11-25T14:01:00Z','method':'GET','path':'/tasks/'+('long-segment-'*12),'status_code':404,'duration_ms':12}]);generate_project(deps,'tasks-demo')
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def make(w,h,path,login=False,published=False):
            page=browser.new_page(viewport={'width':w,'height':h},device_scale_factor=1,has_touch=True,is_mobile=True);page.on('pageerror',lambda e:errors.append(str(e)))
            if published:page.set_content(dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'],wait_until='load');return page
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':'' if login else cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            page.set_content(dispatch('GET',path,deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#loginForm' if login else '#application')).to_be_visible(timeout=15000);return page
        def check(page,name,w,h,dialog=None):
            page.wait_for_timeout(280)
            dims=page.evaluate('''()=>({width:innerWidth,layout:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,header:document.querySelector('.site-header')?.getBoundingClientRect().height||0})''')
            assert dims['layout']==w and dims['scroll']<=dims['layout']+1,(name,w,h,dims)
            if dialog:
                loc=page.locator(dialog);expect(loc).to_be_visible();d=loc.evaluate('e=>({w:e.clientWidth,sw:e.scrollWidth,h:e.getBoundingClientRect().height,top:e.getBoundingClientRect().top,bottom:e.getBoundingClientRect().bottom})');assert d['sw']<=d['w']+1 and d['top']>=-1 and d['bottom']<=h+1,(name,w,h,d)
                if w<=740:assert loc.bounding_box()['width']>=w-17,(name,w,h,d)
            if w<=740:
                for selector in ['.site-header .nav-home','.site-header .nav-help','.site-header #guestLogin','.site-header #accountToggle']:
                    control=page.locator(selector).first
                    if control.is_visible():assert abs(control.bounding_box()['height']-44)<1,(name,w,selector,control.bounding_box())
                for tabs in page.locator('.source-tabs:visible').all():
                    bounds=tabs.bounding_box();buttons=tabs.locator('button:visible').all()
                    for button in buttons:
                        box=button.bounding_box();assert box['height']>=43 and box['x']+box['width']<=bounds['x']+bounds['width']+1,(name,w,box,bounds)
            results.append({'size':f'{w}x{h}','state':name,**dims});
            if w in [320,390,568,768]:page.screenshot(path=out/f'{w}x{h}_{name}.png',animations='disabled')
        for w,h in SIZES:
            page=make(w,h,'/',login=True);check(page,'login',w,h);page.close()
            page=make(w,h,'/');expect(page.locator('.home-card')).to_have_count(1);check(page,'projects',w,h);page.close()
            page=make(w,h,'/connect');expect(page.locator('#connectEditor')).to_be_visible();check(page,'connect',w,h);page.close()
            page=make(w,h,'/projects/tasks-demo');expect(page.locator('#liveDocument')).to_be_visible();check(page,'document',w,h)
            if w<=740:page.locator('.doc-menu-button').tap();expect(page.locator('#sidebar')).to_be_visible();check(page,'contents',w,h)
            page.locator('[data-endpoint-nav]').filter(has_text='/tasks').first.tap();expect(page.locator('[data-endpoint][open]').first).to_be_visible();check(page,'method',w,h)
            if w<=740:
                opened=page.locator('[data-endpoint][open]').first
                bounds=opened.locator('summary').first.bounding_box();header=page.locator('.site-header').bounding_box();sticky=page.locator('.site-header').evaluate("e=>getComputedStyle(e).position==='sticky'")
                assert bounds['y']>=(header['height']-2 if sticky else -2) and bounds['y']<h,(w,h,bounds,header)
                tables=opened.locator('.table-scroll');table=tables.first;table.scroll_into_view_if_needed();scroll=table.evaluate('e=>{e.scrollLeft=e.scrollWidth;return {position:e.scrollLeft,extent:e.scrollWidth-e.clientWidth}}');assert scroll['extent']>0 and scroll['position']>0,(w,h,scroll)
                check(page,'table_scroll',w,h)
            page.locator('#openShare').tap();expect(page.locator('#shareEnabled')).to_be_enabled();
            if page.locator('#shareEnabled').is_checked():
                page.locator('#shareEnabled').uncheck();expect(page.locator('#shareDetails')).to_be_hidden();expect(page.locator('#shareEnabled')).to_be_enabled()
            page.locator('#shareEnabled').check()
            expect(page.locator('#shareDetails')).to_be_visible();check(page,'share',w,h,'#shareDialog');
            if w<=740:
                expect(page.locator('#folioToast')).to_be_visible();expect(page.locator('#toastText')).to_have_text('Публичный доступ включён')
                toast=page.locator('#folioToast');expect(toast).to_have_class('folio-toast is-dialog-notice');t=toast.bounding_box();d=page.locator('#shareDialog').bounding_box();f=page.locator('#doneShare').bounding_box();assert t['x']>=d['x'] and t['x']+t['width']<=d['x']+d['width']+1 and t['y']+t['height']<=f['y']+1,(w,h,t,d,f)
                page.locator('#dismissToast').tap();expect(toast).to_be_hidden();check(page,'share_without_notice',w,h,'#shareDialog')
            page.locator('#doneShare').tap();expect(page.locator('#shareDialog')).to_be_hidden();page.close()
            page=make(w,h,'/projects/tasks-demo/logs');expect(page.locator('.activity-table tbody tr')).to_have_count(2);check(page,'activity',w,h)
            if w<=740:
                for selector in ['#refreshActivity','#logSearch','#logMethod','#logStatus','#toggleLogDates','#logSort','#logSource','#logMinMs','.request-open']:
                    assert page.locator(selector).first.bounding_box()['height']>=43,(w,h,selector)
            page.locator('.request-open').first.tap();check(page,'request',w,h,'#requestDialog');page.locator('#doneRequest').tap();expect(page.locator('#requestDialog')).to_be_hidden()
            page.locator('a[href="#import"]:visible').first.tap();check(page,'import',w,h,'#contextDialog');page.locator('#contextDialog [data-close-context]:visible').tap();expect(page.locator('#contextDialog')).to_be_hidden()
            for panel in ['settings','spec','integration']:
                page.locator('#projectMenu summary').tap();page.locator(f'#projectMenu a[href="#{panel}"]').tap();check(page,panel,w,h,'#contextDialog')
                if w<=740:assert page.locator('#closeContext').bounding_box()['height']>=43
                if panel=='integration':
                    page.locator('#integrationDirectMode').tap();check(page,'integration_direct',w,h,'#contextDialog')
                if panel=='settings':
                    page.locator('#openDelete').tap();check(page,'delete',w,h,'#deleteDialog');expect(page.locator('#commitDelete')).to_be_disabled();page.locator('#cancelDelete').tap();expect(page.locator('#contextDialog')).to_be_visible()
                page.locator('#closeContext').tap();expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('[data-tab=logs]')).to_have_attribute('aria-current','page')
            page.locator('[data-tab=overview]').tap();page.locator('#generate').tap();check(page,'generation',w,h,'#generationDialog');page.locator('#closeGeneration').tap();expect(page.locator('#generationDialog')).to_be_hidden();page.close()
            page=make(w,h,'/projects/tasks-demo/docs',published=True);expect(page.locator('[data-endpoint]').first).to_be_visible();check(page,'published',w,h);page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'states':results,'page_errors':errors,'transport':'isolated SQLite, touch-emulated Chromium, Python dispatch with simulated cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,default=Path('docs/stage15-screens'));a.add_argument('--chromium',default='/usr/bin/chromium');a.add_argument('--quick',action='store_true');x=a.parse_args();SIZES[:]=[(320,568),(568,320)] if x.quick else SIZES;main(x.output,x.chromium)

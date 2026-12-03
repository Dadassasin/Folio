# Браузерная проверка уведомлений.
"""Регрессия: компактное уведомление об успехе не меняет компоновку; ошибки остаются встроенными."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project
from api_autodoc.config import ROOT

def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding="utf-8")},'tasks-demo');generate_project(deps,'tasks-demo')
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        for width,height in [(1440,900),(390,844)]:
            state={'fail':False};page=browser.new_page(viewport={'width':width,'height':height});page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                if state['fail'] and method=='PATCH':return {'status':503,'body':json.dumps({'error':'Ошибка сохранения'}),'headers':{'Content-Type':'application/json'}}
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
            page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API');expect(page.locator('#folioToast')).to_be_hidden();
            def save():
                page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.locator('#saveSettings').click()
            save();expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('#folioToast')).to_be_visible();expect(page.locator('#toastText')).to_have_text('Настройки сохранены');expect(page.locator('#message')).to_be_empty();assert page.locator('#folioToast').evaluate('(n)=>getComputedStyle(n).position')=='fixed'
            page.wait_for_timeout(200); page.screenshot(path=out/f'{width}_toast.png',animations='disabled'); before=page.locator('#projectName').bounding_box();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');
            page.mouse.move(2,2);expect(page.locator('#folioToast')).to_be_hidden(timeout=6500);after=page.locator('#projectName').bounding_box();assert before==after,(before,after);checks.append(f'{width}: auto dismissal and no layout shift')
            save();expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('#folioToast')).to_be_visible();page.locator('#dismissToast').click();expect(page.locator('#folioToast')).to_be_hidden();checks.append(f'{width}: manual dismissal')
            state['fail']=True;save();expect(page.locator('#settingNameError')).to_contain_text('Ошибка сохранения');expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#folioToast')).to_be_hidden();checks.append(f'{width}: errors remain inline');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

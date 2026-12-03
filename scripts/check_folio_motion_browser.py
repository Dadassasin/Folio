# Браузерная проверка анимаций.
"""Измерение реальных промежуточных кадров через браузерный мост диспетчеризации, а не только по снимкам."""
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
        deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks-with-files.yaml').read_text(encoding="utf-8")},'tasks-demo');generate_project(deps,'tasks-demo')
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        b=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def page_for(embedded=True,reduced='no-preference'):
            page=b.new_page(viewport={'width':1440,'height':1000},reduced_motion=reduced);page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
            path='/projects/tasks-demo/logs' if embedded else '/projects/tasks-demo/docs';html=dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'];page.set_content(html.replace('</head>',shim+'</head>'),wait_until='load')
            if embedded:expect(page.locator('#projectName')).to_have_text('Tasks API',timeout=15000)
            return page
        page=page_for(False)
        e=page.locator('[data-endpoint]').first
        # Получаем кадры в одной задаче JS, чтобы избежать разброса времени автоматизации.
        result=e.evaluate('''async d=>{const wait=ms=>new Promise(r=>setTimeout(r,ms));const h=()=>d.getBoundingClientRect().height;const click=()=>d.querySelector('summary').click();const closed=h();click();await wait(65);const middle=h();await wait(260);const opened=h();click();await wait(65);const closing=h();await wait(260);const end=h();return {closed,middle,opened,closing,end,open:d.open}}''')
        assert result['closed']<result['middle']<result['opened'],result
        assert result['closed']<result['closing']<result['opened'],result
        assert abs(result['end']-result['closed'])<2 and not result['open'],result
        checks.append({'name':'published disclosure intermediate frames in both directions','measurements':result})
        result=e.evaluate('''async d=>{const wait=ms=>new Promise(r=>setTimeout(r,ms));const click=()=>d.querySelector('summary').click();click();await wait(35);click();await wait(35);click();await wait(300);return {open:d.open,height:d.getBoundingClientRect().height,inlineHeight:d.style.height}}''')
        assert result['open'] and not result['inlineHeight'],result;checks.append({'name':'rapid reversal leaves natural height','measurements':result});page.screenshot(path=out/'01_method_open.png',animations='disabled');page.close()
        page=page_for();page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.wait_for_timeout(250)
        result=page.evaluate('''async()=>{const d=document.querySelector('#contextDialog');document.querySelector('#closeContext').click();await new Promise(r=>setTimeout(r,50));return {open:d.open,closing:d.hasAttribute('data-motion-closing'),opacity:+getComputedStyle(d).opacity,body:!!d.querySelector('[data-panel=settings]')}}''')
        assert result['open'] and result['closing'] and result['body'] and 0<result['opacity']<1,result
        expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('[data-tab=logs]')).to_have_attribute('aria-current','page');expect(page.locator('#projectMenu summary')).to_be_focused();checks.append({'name':'animated dialog close keeps content, tab and restores focus','measurements':result})
        page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.wait_for_timeout(250);page.screenshot(path=out/'02_dialog_open.png',animations='disabled');page.close()
        page=page_for(False,'reduce');e=page.locator('[data-endpoint]').first
        result=e.evaluate('''d=>{const summary=d.querySelector('summary');summary.click();const open=d.open;const duration=getComputedStyle(d,'::details-content').transitionDuration;summary.click();return {open,closed:!d.open,duration}}''')
        assert result['open'] and result['closed'] and result['duration']=='0s',result;checks.append({'name':'reduced motion disclosure','measurements':result});page.close()
        page=page_for(True,'reduce');page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden();assert page.locator('[data-motion-closing]').count()==0;checks.append({'name':'reduced motion dialog closes without animation'});page.close();b.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'local service dispatch, isolated SQLite, simulated cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,default=Path('docs/stage13-screens'));a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

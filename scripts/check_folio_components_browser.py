# Браузерная проверка общих компонентов.
"""Визуальная регрессия обновления 01, реальная диспетчеризация и изолированная SQLite."""
import argparse, json, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project, generate_project, ingest
from api_autodoc.service import dispatch


def main(out, chromium):
    out.mkdir(parents=True, exist_ok=True)
    checks, errors = [], []
    spec = (ROOT/'api/tasks.yaml').read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        deps = make_deps(Path(tmp))
        create_project(deps, {'yaml': spec, 'capture_bodies':True}, 'tasks-demo')
        ingest(deps,'tasks-demo',[{'request_id':'component-audit-1','timestamp':'2026-11-26T13:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':12}])
        cookie = dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        b = p.chromium.launch(executable_path=chromium, headless=True,args=['--no-sandbox'])
        def make(path,width=1440,height=900,standalone=False):
            page=b.new_page(viewport={'width':width,'height':height},reduced_motion='reduce')
            page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps)
                return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
            markup=dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body']
            page.set_content(markup if standalone else markup.replace('</head>',shim+'</head>'),wait_until='load')
            if not standalone:expect(page.locator('#application')).to_be_visible()
            return page
        def shot(page,name,full=False):page.screenshot(path=out/name,full_page=full,animations='disabled')
        def check_focus(locator):
            locator.focus()
            s=locator.evaluate('e=>({outline:getComputedStyle(e).outlineStyle,offset:parseFloat(getComputedStyle(e).outlineOffset),width:parseFloat(getComputedStyle(e).outlineWidth)})')
            assert s['outline']=='solid' and s['offset']<=-2 and s['width']>=2,s
        def check_accordion(locator):
            summary=locator.locator(':scope > summary')
            summary.click()
            expect(locator).to_have_attribute('open','')
            s=summary.evaluate('e=>({left:parseFloat(getComputedStyle(e).paddingLeft),right:parseFloat(getComputedStyle(e).paddingRight),gap:parseFloat(getComputedStyle(e).gap)})')
            assert s['left']>=12 and s['right']>=12,s
            content=locator.locator(':scope > .accordion-content')
            expect(content).to_be_visible()
            box=locator.bounding_box(); c=content.bounding_box()
            assert c['y']+c['height']<=box['y']+box['height']+1,(box,c)
            assert locator.evaluate('e=>parseFloat(getComputedStyle(e).borderLeftWidth)')>=1
        for width,height in [(1440,900),(390,844),(320,568)]:
            page=make('/connect',width,height)
            page.locator('#specFile').set_input_files({'name':'tasks.yaml','mimeType':'text/yaml','buffer':spec.encode()})
            expect(page.locator('#validation')).to_be_visible()
            check_accordion(page.locator('#relatedGroup'))
            check_accordion(page.locator('#advancedSpec'))
            page.locator('#relatedFiles').set_input_files({'name':'item.yaml','mimeType':'text/yaml','buffer':b'Item: {type: string}'})
            expect(page.locator('#relatedPaths .field')).to_have_count(1)
            page.locator('#specOrigin').focus();check_focus(page.locator('#specOrigin'))
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            expect(page.locator('#relatedFileSummary')).to_have_text('1 файл')
            expect(page.locator('#addRelated')).to_have_text('+ Добавить файлы')
            checks.append(f'connect {width}: enclosing border, inset focus, file styling and no overflow')
            shot(page,f'01_connect_{width}.png',True);page.close()
        page=make('/projects/tasks-demo');expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('[data-endpoint]')).to_have_count(5)
        row=page.locator('[data-endpoint]').first;row.locator('summary').click();expect(row).to_have_attribute('open','')
        assert row.locator('summary').evaluate('e=>parseFloat(getComputedStyle(e).paddingLeft)')>=16
        shot(page,'02_preview_methods.png');checks.append('pre-generation method headers and padding')
        page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#bodyFieldsGroup')).to_be_visible()
        check_accordion(page.locator('#bodyFieldsGroup'));check_focus(page.locator('#bodyFields'));shot(page,'03_settings.png');checks.append('settings accordion and focus ring inside border')
        page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_hidden()
        page.locator('[data-tab=logs]').click();expect(page.locator('#logMethod')).to_be_visible();
        for sel in ('#logMethod','#logStatus'):
            assert page.locator(sel).evaluate("e=>getComputedStyle(e).backgroundImage.startsWith('url(')")
        shot(page,'04_activity.png');checks.append('activity select arrows');page.close()
        generate_project(deps,'tasks-demo');page=make('/projects/tasks-demo/docs',standalone=True)
        ep=page.locator('[data-endpoint]').first;expect(ep).to_be_visible();ep.locator('summary').first.click();
        if ep.get_attribute('open') is None:ep.locator('summary').first.click()
        expect(ep).to_have_attribute('open','');assert ep.locator('summary').first.evaluate('e=>parseFloat(getComputedStyle(e).paddingLeft)')>=16
        shot(page,'05_exported_document.png');checks.append('standalone HTML uses shared component layer');page.close();b.close()
        assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors},ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);parser.add_argument('--chromium',default='/usr/bin/chromium');args=parser.parse_args();main(args.output,args.chromium)

# Браузерная проверка предпросмотра и опубликованного документа.
"""Предпросмотр и опубликованный документ используют общий интерфейс чтения; без реальных вызовов ИИ."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from check_folio_generation_browser import MeteredAI
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,ingest
from api_autodoc.config import ROOT


def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
        deps=(*make_deps(Path(tmp))[:3],MeteredAI());spec=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')
        # Добавляем реальные сведения о контакте и серверах для проверки нового представления.
        import yaml
        data=yaml.safe_load(spec);data['info']['contact']={'name':'API support','email':'support@example.test'}
        data['servers']=[{'url':'https://{region}.example.test/v1','variables':{'region':{'default':'eu','enum':['eu','us']}}}]
        create_project(deps,{'spec':data,'capture_bodies':True,'base_url':'https://eu.example.test/v1'},'tasks-demo')
        ingest(deps,'tasks-demo',[{'request_id':'test-one','timestamp':'2026-11-25T14:18:40Z','method':'POST','path':'/tasks','status_code':201,'duration_ms':18.2,'request_body':{'title':'Real sample'},'response_body':{'id':'42','title':'Real sample','completed':False}}])
        cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
        browser=pw.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def open_page(w=1440,h=900):
            page=browser.new_page(viewport={'width':w,'height':h},reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                res=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':res['statusCode'],'body':res['body'],'headers':res['headers']}
            page.expose_binding('folioDispatch',call)
            shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load')
            expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('[data-endpoint]')).to_have_count(5);return page
        def shot(page,name):page.screenshot(path=out/name,animations='disabled')
        page=open_page();expect(page.locator('#documentFallback')).to_be_hidden();expect(page.locator('#readiness')).to_contain_text('Предпросмотр по OpenAPI');expect(page.locator('#sidebar')).to_be_visible();expect(page.locator('#documentActions')).to_be_hidden();assert page.get_by_text('Ответы по OpenAPI',exact=True).count()==0
        shot(page,'01_preview.png');checks.append('same navigation in private preview, no response status blocks or export actions')
        page.locator('.doc-contract-info summary').first.click();expect(page.locator('.doc-contract-info').first).to_contain_text('API support');expect(page.locator('.doc-contract-info').first).to_contain_text('https://us.example.test/v1');assert 'variants_truncated' not in page.locator('.article').inner_text();shot(page,'02_metadata.png');checks.append('readable server variables, contact and metadata')
        page.locator('#filterEndpoints').fill('POST');expect(page.locator('[data-endpoint]:visible')).to_have_count(1);page.locator('#filterEndpoints').fill('');post=page.locator('[data-endpoint]').filter(has=page.locator('summary > .http-method',has_text='POST')).first;key=post.get_attribute('id');page.locator(f'[data-endpoint-nav][href="#{key}"]').click();expect(post).to_have_attribute('open','');expect(post).to_contain_text('Примеры будут добавлены');shot(page,'03_preview_method.png');checks.append('preview search and detail')
        page.locator('#generate').click();expect(page.locator('#generationStateTitle')).to_have_text('Документация готова',timeout=25000);page.locator('#viewGeneratedDocument').click();expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('#documentActions')).to_be_visible();expect(page.locator('[data-endpoint]')).to_have_count(5);expect(page.locator('#readiness')).to_be_hidden();shot(page,'04_generated.png');checks.append('generation switches same workspace to published document')
        page.locator(f'[data-endpoint-nav][href="#{key}"]').click();post=page.locator('[data-endpoint]').filter(has=page.locator('summary > .http-method',has_text='POST')).first;expect(post).to_contain_text('Real sample');expect(post).to_contain_text('Ответы по OpenAPI');shot(page,'05_generated_method.png');checks.append('same method anchor, real samples and response contract after generation');page.close()
        for w,h in [(390,844),(320,600)]:
            page=open_page(w,h);assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.locator('.doc-menu-button').click();expect(page.locator('#sidebar')).to_be_visible();page.locator(f'[data-endpoint-nav][href="#{key}"]').click();expect(page.locator('[data-endpoint][open]')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');shot(page,f'06_mobile_{w}.png');checks.append(f'published responsive {w}px');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'Python dispatch with isolated SQLite; browser fetch and cookie shim; offline test AI'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');args=a.parse_args();main(args.output,args.chromium)

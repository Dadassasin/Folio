# Браузерная проверка итоговых сценариев взаимодействия.
"""Регрессия удаления, успешной генерации, предупреждений и значка созданной страницы."""
import json,sys,tempfile,os,time
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,generate_project,repo
from api_autodoc.config import ROOT
from dataclasses import replace

class Model:
    enabled=True;model='fake';folder='fake'
    def describe_metered(self,ep):
        time.sleep(.4)
        return {'description':'Описание '+ep['key'],'source':'yandexgpt','input_tokens':100,'output_tokens':20}

out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
    base=make_deps(Path(tmp));deps=(*base[:3],Model());spec=(ROOT/'api/tasks.yaml').read_text();create_project(deps,{'yaml':spec},'tasks-demo');errors=[];checks=[]
    cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    def page_for(path,w=1440):
        page=browser.new_page(viewport={'width':w,'height':900});page.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        page.expose_binding('folioDispatch',call)
        shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
        page.set_content(dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#application')).to_be_visible();return page
    def shot(page,name):page.screenshot(path=out/name,animations='disabled')
    page=page_for('/projects/tasks-demo');expect(page.locator('#liveDocument')).to_be_visible()
    page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#publicationPolicy')).to_have_count(0)
    page.locator('#settingName').fill('Unsaved draft');page.locator('#captureBodies').check();page.locator('#openDelete').click();expect(page.locator('#deleteDialog')).to_be_visible();expect(page.locator('#contextDialog')).to_be_hidden();assert page.locator('dialog[open]').count()==1;shot(page,'01_delete.png');expect(page.locator('#commitDelete')).to_be_disabled();page.locator('#deleteConfirm').fill('Tasks API');expect(page.locator('#commitDelete')).to_be_enabled();page.locator('#cancelDelete').click();expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#settingName')).to_have_value('Unsaved draft');expect(page.locator('#captureBodies')).to_be_checked();checks.append('single deletion dialog and restoration of draft')
    page.locator('#openDelete').click();page.keyboard.press('Escape');expect(page.locator('#contextDialog')).to_be_visible();expect(page.locator('#settingName')).to_have_value('Unsaved draft');checks.append('Escape restores settings');page.locator('#closeContext').click();expect(page.locator('#contextDialog')).to_be_hidden()
    gen=page.locator('#generate');width=gen.bounding_box()['width'];gen.click();expect(gen).to_have_attribute('data-job-state','running');gen.click();expect(page.locator('#generationDialog')).to_be_visible();expect(page.locator('#generationStateTitle')).to_have_text('Документация готова',timeout=25000);expect(page.locator('#generationDocument')).to_be_visible();expect(page.locator('#viewGeneratedDocument')).to_be_hidden();expect(page.locator('#dismissGeneration')).to_have_text('Готово');shot(page,'02_done_modal.png');page.locator('#dismissGeneration').click();expect(page.locator('#generationDialog')).to_be_hidden();expect(gen).to_have_attribute('data-job-state','done');assert gen.bounding_box()['width']==width;shot(page,'03_green.png');expect(gen).to_have_text('Обновить документацию',timeout=10000);expect(gen).to_have_attribute('data-job-state','idle');expect(page.locator('#documentActions')).to_be_visible();checks.append('success modal retains card; green state then idle, no resize')
    page.close();page=page_for('/projects/tasks-demo');expect(page.locator('#generate')).to_have_attribute('data-job-state','idle');checks.append('no success animation on opening published project');page.close()
    page=page_for('/connect');page.locator('#specFile').set_input_files({'name':'tasks.yaml','mimeType':'text/plain','buffer':spec.encode()});expect(page.locator('#validation')).to_be_visible();expect(page.locator('.spec-warning-item')).not_to_have_count(0);shot(page,'04_warning.png');page.locator('#connectSubmit').click();expect(page.locator('#connectSuccess')).to_be_visible();mark=page.locator('#firstMark');expect(mark.locator('svg')).to_have_count(1);assert mark.evaluate('e=>{const a=e.getBoundingClientRect(),b=e.firstElementChild.getBoundingClientRect(),c=e.nextElementSibling.getBoundingClientRect();return Math.abs(a.y+a.height/2-b.y-b.height/2)<1&&Math.abs(a.x+a.width/2-b.x-b.width/2)<1&&Math.abs(a.y+a.height/2-c.y-c.height/2)<1}');shot(page,'05_created.png');checks.append('warning presentation and centered success SVG');page.close()
    page=page_for('/connect',390);page.locator('#specFile').set_input_files({'name':'tasks.yaml','mimeType':'text/plain','buffer':spec.encode()});expect(page.locator('#validation')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');shot(page,'06_mobile.png');checks.append('mobile warning fits');page.close();browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'dispatch bridge, test model'},ensure_ascii=False,indent=2))

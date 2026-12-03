# Браузерная проверка оформления интерфейса.
import sys,json,tempfile,time,os,argparse,shutil
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project, generate_project
from api_autodoc.config import ROOT
parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('polish-screens'));out=parser.parse_args().output;out.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
 deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')},'tasks-demo')
 cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
 browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH') or shutil.which('chromium'),headless=True,args=['--no-sandbox']); errors=[]
 def make(path,auth=True,width=1440):
  page=browser.new_page(viewport={'width':width,'height':900});page.on('pageerror',lambda e:errors.append(str(e)))
  def call(source,path,method,body,headers):
   r=dispatch(method,path,body,{**headers,**({'Cookie':cookie} if auth else {})},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
  page.expose_binding('folioDispatch',call)
  shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
  markup=dispatch('GET',path,headers={'Cookie':cookie} if auth else {},deps=deps)['body'];page.set_content(markup.replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#application')).to_be_visible();return page
 page=make('/projects/tasks-demo');expect(page.locator('#liveDocument')).to_be_visible();assert page.title()=='Tasks API';assert page.locator('#analytics').count()==0;assert page.locator('.site-header [data-tab]').count()==0;expect(page.locator('.project-local-tabs [data-tab=overview]')).to_have_attribute('aria-current','page');page.screenshot(path=out/'01_project.png');page.locator('.project-local-tabs [data-tab=logs]').click();expect(page.locator('#activityEmpty')).to_be_visible();expect(page.locator('#refreshActivity')).to_be_hidden();page.screenshot(path=out/'02_activity.png');page.locator('.project-local-tabs [data-tab=overview]').click();expect(page.locator('#liveDocument')).to_be_visible();page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#spec"]').click();expect(page.locator('#contextDialog')).to_be_visible();page.locator('summary').filter(has_text='Исходный OpenAPI').click();page.wait_for_timeout(300);assert page.locator('#currentSpec').evaluate('e=>getComputedStyle(e).scrollbarColor')!='auto';page.screenshot(path=out/'03_spec.png');page.locator('#closeContext').click();expect(page.locator('#contextDialog')).to_be_hidden();page.close()
 page=make('/');expect(page.locator('.home-card')).to_have_count(1);summary=page.locator('.home-menu summary');summary.click();assert summary.evaluate('e=>{const a=e.getBoundingClientRect(),b=e.querySelector("svg").getBoundingClientRect();return Math.abs(a.x+a.width/2-b.x-b.width/2)<1&&Math.abs(a.y+a.height/2-b.y-b.height/2)<1}');page.screenshot(path=out/'04_menu.png');page.close()
 for auth in (True,False):
  page=make('/help/start',auth);expect(page.locator('#accountToggle')).to_be_visible() if auth else expect(page.locator('#guestLogin')).to_be_visible();page.close()
 generate_project(deps,'tasks-demo');page=make('/projects/tasks-demo');expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('.doc-coverage-note')).to_have_count(0);assert page.locator('#analytics').count()==0;page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#runs"]').click();expect(page.locator('.run-row')).to_have_count(1);page.locator('.run-row').click();expect(page.locator('.run-inline-detail')).to_be_visible();expect(page.locator('.run-inline-detail a').first).to_be_visible();expect(page.locator('.run-row')).to_have_attribute('aria-expanded','true');page.screenshot(path=out/'05_runs.png');page.locator('.run-row').click();expect(page.locator('.run-inline-detail')).to_be_hidden();page.close()
 page=make('/projects/tasks-demo',width=390);expect(page.locator('#liveDocument')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth');page.screenshot(path=out/'06_mobile.png',full_page=True);page.close();browser.close();assert not errors,errors;print('All polish browser checks passed')

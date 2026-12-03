# Браузерная проверка оформления интерфейса.
"""Контекстные ссылки справки на реально сформированных страницах с изолированной локальной диспетчеризацией."""
import sys,tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project,generate_project,ingest
from api_autodoc.service import dispatch

out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
    deps=make_deps(Path(tmp));create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')},'tasks-demo');generate_project(deps,'tasks-demo');ingest(deps,'tasks-demo',[{'request_id':'ui5-link-check','timestamp':'2026-11-27T10:00:00Z','method':'GET','path':'/tasks','status_code':200,'duration_ms':15}])
    cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox']);errors=[];styles=[]
    def make(path,width):
        page=browser.new_page(viewport={'width':width,'height':900});page.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        page.expose_binding('folioDispatch',call);shim="<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>"
        page.set_content(dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');return page
    def check(page,link,name,width):
        expect(link).to_be_visible();expect(link.locator('svg')).to_have_count(1)
        page.mouse.move(1,1)
        style=link.evaluate('e=>{const s=getComputedStyle(e);return [s.fontSize,s.fontWeight,s.color,s.textDecorationLine,s.gap,getComputedStyle(e.querySelector("svg")).width]}')
        assert style[0]=='13px' and style[1]=='500' and style[3]=='none' and style[4]=='8px' and style[5]=='16px', (name,style)
        styles.append(style);link.hover();assert link.locator('span').evaluate('e=>getComputedStyle(e).textDecorationLine')=='underline',name
        page.mouse.move(1,1);page.screenshot(path=out/f'{name}_{width}.png',animations='disabled');assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),name
    for width in [1440,390]:
        page=make('/projects/tasks-demo/logs',width);expect(page.locator('#projectName')).to_have_text('Tasks API')
        for panel,label in [('settings','Безопасность данных'),('integration','Как это работает'),('import','Форматы и примеры'),('spec','Подробнее')]:
            if panel=='import':page.locator('#activityRecords a[href="#import"]').click()
            else:page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#'+panel+'"]').click()
            expect(page.locator('#contextDialog')).to_be_visible()
            if panel=='spec':page.locator('#advancedSpec summary').click()
            check(page,page.locator('#contextDialog .folio-help-link').filter(has_text=label),panel,width)
            page.locator('#closeContext').click();expect(page.locator('#contextDialog')).to_be_hidden()
        page.close();page=make('/connect',width);check(page,page.locator('#connectEditor .connect-footer .folio-help-link'),'connect',width);page.close()
    browser.close();assert not errors,errors;assert all(s==styles[0] for s in styles),styles
    print('10 contextual link checks passed (5 links at 2 viewport widths); 0 JS errors; identical computed styles and hover behavior.')

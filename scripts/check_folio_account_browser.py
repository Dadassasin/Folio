# Браузерная проверка аккаунта.
"""Браузерные проверки через мост диспетчеризации, без сетевых учётных данных."""
import sys,tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch
from api_autodoc.platform import session_response

out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
    cfg=Config(yandex_id_enabled=True,yandex_id_client_id='test-client',yandex_id_client_secret='test-secret',session_secret='x'*48,admin_token='test-admin-key-very-long',access_code_enabled=True,platform_enabled=True,db_backend='sqlite',storage_backend='local')
    store=SQLiteStore(Path(tmp)/'db.sqlite');store.seed();files=LocalArtifacts(Path(tmp)/'files');deps=(cfg,store,files,AIDescriber());errors=[]
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
    def create_page(path,width,kind):
        owner='legacy' if kind=='local' else 'yandex-'+'a'*64
        profile={'name':'Александр Иванов','login':'alex.ivanov'} if kind=='yandex' else None
        cookie=session_response(cfg,'b'*48,'',owner,profile,store=deps[1])['headers']['Set-Cookie'].split(';')[0] if kind!='guest' else ''
        page=browser.new_page(viewport={'width':width,'height':800});page.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        page.expose_binding('folioDispatch',call)
        shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
        page.set_content(dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');return page
    for name,path,width,kind in [('desktop','/',1280,'yandex'),('mobile','/',390,'yandex'),('local','/',1280,'local'),('old_session','/',1280,'old'),('help_signed','/help/start',1280,'yandex'),('help_guest','/help/start',1280,'guest'),('help_mobile','/help/import',320,'guest'),('login','/login',390,'guest')]:
        page=create_page(path,width,kind)
        if kind!='guest':
            expect(page.locator('#accountToggle')).to_be_visible();expect(page.locator('#accountPanel')).to_be_hidden();page.locator('#accountToggle').click();expect(page.locator('#accountPanel')).to_be_visible();expect(page.locator('#logout')).to_be_enabled();expect(page.locator('#guestLogin')).to_be_hidden()
            expected={'yandex':'Александр Иванов','local':'Локальный аккаунт','old':'Яндекс ID'}[kind];expect(page.locator('#accountFullName')).to_have_text(expected)
            expect(page.locator('.account-provider')).to_have_count(0)
            if kind=='yandex':
                expect(page.locator('#accountLogin')).to_have_text('alex.ivanov');expect(page.locator('#accountProviderMark')).to_be_visible();assert page.locator('#accountProviderMark svg').count()==1
                mark=page.locator('#accountProviderMark').bounding_box();login=page.locator('#accountLogin').bounding_box();assert abs(mark['y']+mark['height']/2-login['y']-login['height']/2)<2
            if kind=='local':expect(page.locator('#accountProviderMark')).to_be_hidden();expect(page.locator('#accountLogin')).to_have_text('Вход по ключу доступа')
            if kind=='old':expect(page.locator('#accountRelogin')).to_be_visible()
            rect=page.locator('#accountPanel').bounding_box();assert rect['x']>=0 and rect['x']+rect['width']<=width+1,rect
            page.wait_for_timeout(220);page.screenshot(path=out/(name+'.png'));expect(page.locator('#logoutAll')).to_have_count(0);page.keyboard.press('Escape');expect(page.locator('#accountPanel')).to_be_hidden();page.locator('#accountToggle').click();page.mouse.click(8,400);expect(page.locator('#accountPanel')).to_be_hidden()
        elif path.startswith('/help'):
            expect(page.locator('#application')).to_be_visible();expect(page.locator('#guestLogin')).to_be_visible();expect(page.locator('#accountMenu')).to_be_hidden();expect(page.locator('.nav-home')).to_be_hidden();page.locator('#helpSearch').fill('duration_ms');expect(page.locator('#helpResults')).to_contain_text('Форматы импорта');page.locator('#helpSearch').fill('');page.screenshot(path=out/(name+'.png'))
        else:
            expect(page.locator('#oauthLogin')).to_be_visible();expect(page.locator('.auth-help-link')).to_have_attribute('href','/help/start');page.screenshot(path=out/(name+'.png'))
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),name
        page.close()
    browser.close();assert not errors,errors
    print('8 account/help browser scenarios passed; 0 JS errors (dispatch bridge)')

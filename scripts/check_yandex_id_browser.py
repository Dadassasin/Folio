# Браузерная проверка входа через Яндекс ID.
"""Отображение настоящего шаблона входа в Chromium через мост диспетчеризации без реальных данных OAuth."""
import sys,tempfile
from pathlib import Path
from dataclasses import replace
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch

out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
    cfg=Config(yandex_id_enabled=True,yandex_id_client_id='test-client',yandex_id_client_secret='test-secret',session_secret='x'*48,admin_token='test-admin-key-very-long',access_code_enabled=True,platform_enabled=True,db_backend='sqlite',storage_backend='local')
    store=SQLiteStore(Path(tmp)/'db.sqlite');store.seed();files=LocalArtifacts(Path(tmp)/'files');ai=AIDescriber();errors=[]
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
    for name,config,width in [('both',cfg,1280),('only',replace(cfg,access_code_enabled=False),1280),('mobile',cfg,390),('code',replace(cfg,yandex_id_enabled=False),1280)]:
        deps=(config,store,files,ai);page=browser.new_page(viewport={'width':width,'height':800});page.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,headers,deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        page.expose_binding('folioDispatch',call)
        shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
        page.set_content(dispatch('GET','/login',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load')
        expect(page.locator('#authChecking')).to_be_hidden();expect(page.locator('#application')).to_be_hidden()
        if config.yandex_id_enabled:
            expect(page.locator('#oauthLogin')).to_be_visible();expect(page.locator('.yandex-login')).to_have_attribute('href','/auth/yandex/start')
        else:expect(page.locator('#oauthLogin')).to_be_hidden()
        if config.access_code_enabled:expect(page.locator('#loginForm')).to_be_visible()
        else:expect(page.locator('#loginForm')).to_be_hidden()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.screenshot(path=out/(name+'.png'));page.close()
    browser.close();assert not errors,errors
    print('4 login display scenarios passed; 0 JS errors (dispatch bridge)')

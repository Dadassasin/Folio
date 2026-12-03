# Браузерная проверка входа.
"""Необязательная браузерная регрессия: реальная диспетчеризация, временная изолированная SQLite и имитация HTTP-моста.
Запуск из корня проекта с установленными Playwright и Chromium. Без облачных вызовов.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from api_autodoc.service import dispatch
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber


def main(out, chromium):
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as d, sync_playwright() as p:
        cfg=Config(admin_token='test-key-stage6',db_backend='sqlite',storage_backend='local',ai_api_key='',ai_folder_id='',platform_enabled=True)
        store=SQLiteStore(Path(d)/'db.sqlite'); store.seed()
        deps=(cfg,store,LocalArtifacts(Path(d)/'artifacts'),AIDescriber())
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        errors=[]; checks=[]
        def make(width,height,fail=False,delay=0):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1)
            page.on('pageerror',lambda e:errors.append(str(e)))
            state={'cookie':'','fail':fail,'posts':0,'delay':delay}
            def call(source,path,method,body,headers):
                if state['fail']:return {'offline':True}
                if method=='POST' and path=='/api/session':state['posts']+=1
                reply=dispatch(method,path,body,{**headers,**({'Cookie':state['cookie']} if state['cookie'] else {})},deps=deps)
                cookie=reply['headers'].get('Set-Cookie')
                if cookie:state['cookie']=cookie.split(';')[0]
                return {'status':reply['statusCode'],'body':reply['body'],'headers':reply['headers']}
            page.expose_binding('folioDispatch',call)
            markup=dispatch('GET','/login',deps=deps)['body']
            shim='''<script>window.fetch=async(path,options={})=>{const method=options.method||'GET';if(method==='POST'&&path==='/api/session')await new Promise(r=>setTimeout(r,''' + str(delay) + '''));const r=await window.folioDispatch(path,method,options.body?JSON.parse(options.body):null,options.headers||{});if(r.offline)throw Error('offline');return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
            page.set_content(markup.replace('</head>',shim+'</head>'),wait_until='load')
            return page,state
        page,state=make(1440,900,delay=500)
        expect(page.locator('#loginForm')).to_be_visible();expect(page.locator('.site-header')).to_be_hidden();expect(page.locator('#application')).to_be_hidden()
        page.screenshot(path=out/'01_login.png',animations='disabled');checks.append('initial form and no navigation')
        key=page.locator('#adminToken'); submit=page.locator('#signIn'); reveal=page.locator('#showPassword')
        submit.click();expect(page.locator('#authKeyError')).to_have_text('Введите ключ доступа.');expect(key).to_be_focused();assert state['posts']==0
        checks.append('empty key validation without request')
        key.fill('wrong-key');expect(page.locator('#authKeyError')).to_be_hidden();reveal.click();expect(key).to_have_attribute('type','text');expect(reveal).to_have_attribute('aria-pressed','true');reveal.click();expect(key).to_have_attribute('type','password');checks.append('show/hide access key')
        submit.click();expect(submit).to_be_disabled();expect(submit).to_have_text('Входим…');expect(submit).to_be_enabled();expect(page.locator('#authKeyError')).to_contain_text('Неверный ключ');expect(key).to_be_focused();expect(page.locator('.site-header')).to_be_hidden();page.screenshot(path=out/'02_invalid_key.png',animations='disabled');checks.append('wrong key and busy state')
        key.fill('test-key-stage6');submit.click();expect(submit).to_be_disabled();page.screenshot(path=out/'03_signing_in.png',animations='disabled');expect(page.locator('#application')).to_be_visible();expect(page.locator('.site-header')).to_be_visible();expect(key).to_have_value('');expect(key).to_have_attribute('type','password');expect(page.locator('#login')).to_be_hidden();checks.append('valid key enters actual backend workspace and clears field')
        page.close()
        page,state=make(1440,900,fail=True);expect(page.locator('#authUnavailable')).to_be_visible();expect(page.locator('#loginForm')).to_be_hidden();page.screenshot(path=out/'04_unavailable.png',animations='disabled');state['fail']=False;page.locator('#retryAuth').click();expect(page.locator('#loginForm')).to_be_visible();checks.append('offline session check and retry');page.close()
        for width,height in [(390,844),(320,568),(844,390)]:
            page,state=make(width,height);expect(page.locator('#loginForm')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth <= innerWidth');key=page.locator('#adminToken');key.focus();page.keyboard.press('Tab');expect(page.locator('#showPassword')).to_be_focused();page.keyboard.press('Tab');expect(page.locator('#signIn')).to_be_focused();checks.append(f'{width}x{height} no overflow and keyboard order');key.blur();page.locator('#signIn').blur()
            if width==390:page.screenshot(path=out/'05_mobile.png',animations='disabled')
            page.close()
        browser.close(); assert not errors,errors
        print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real Python dispatch with browser test bridge; cookies simulated'},ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage6-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');a=parser.parse_args();main(a.output,a.chromium)

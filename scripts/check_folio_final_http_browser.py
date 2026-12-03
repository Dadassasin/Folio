# Браузерная проверка HTTP-интеграции браузера.
"""Итоговый аудит с реальным локальным HTTP, браузерными cookies и тестовым ИИ."""
import argparse
import json
import sys
import tempfile
import threading
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from check_folio_generation_browser import MeteredAI
from api_autodoc import local_server
from api_autodoc.config import ROOT
from api_autodoc.platform import create_project
from api_autodoc.service import dispatch


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    checks, errors = [], []
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        base = make_deps(Path(tmp))
        ai = MeteredAI(); ai.delay = 1.2
        deps = (replace(base[0], allow_offline_generation=False, public_documents=False), *base[1:3], ai)
        create_project(deps, {'yaml': (ROOT/'api/tasks.yaml').read_text(encoding='utf-8')}, 'tasks-demo')
        previous = local_server.dispatch
        local_server.dispatch = lambda *a, **kw: dispatch(*a, deps=deps, **kw)
        server = ThreadingHTTPServer(('127.0.0.1', 0), local_server.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        browser = p.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox', '--no-proxy-server'])
        try:
            context = browser.new_context(viewport={'width': 1440, 'height': 900}, reduced_motion='reduce', timezone_id='Europe/Moscow')
            page = context.new_page(); page.on('pageerror', lambda e: errors.append(str(e)))
            def login():
                expect(page.locator('#loginForm')).to_be_visible()
                page.locator('#adminToken').fill('home-test-key'); page.locator('#signIn').click()
                expect(page.locator('#application')).to_be_visible()
            page.goto(url); login(); expect(page.locator('.home-card')).to_have_count(1)
            cookie = next(c for c in context.cookies() if c['name']=='autodoc_session')
            assert cookie['httpOnly'] and cookie['sameSite']=='Strict'
            assert not page.evaluate('document.cookie.includes("autodoc_session")')
            checks.append('real HTTP session and HttpOnly cookie')
            page.locator('#homeListView').click(); page.locator('#projectSort').select_option('name'); page.reload()
            expect(page.locator('.home-list-mode')).to_be_visible(); expect(page.locator('#projectSort')).to_have_value('name')
            checks.append('list and sort preferences survive real page reload')
            page.locator('.home-card').first.click(); expect(page.locator('#projectName')).to_have_text('Tasks API'); expect(page.locator('#liveDocument')).to_be_visible()
            page.locator('#generate').click(); expect(page.locator('#generate')).to_have_attribute('data-job-state','running'); expect(page.locator('#generationDialog')).to_be_hidden()
            context.clear_cookies(); expect(page.locator('#loginReason')).to_contain_text('Сессия завершилась', timeout=15000)
            login(); expect(page.locator('#generate')).to_have_text('Обновить документацию', timeout=20000); expect(page.locator('#documentActions')).to_be_visible()
            assert len(ai.calls)==5, ai.calls
            checks.append('session loss during generation, reauthentication and no duplicate model calls')
            if page.locator('#generationDialog').is_visible(): page.locator('#dismissGeneration').click()
            page.screenshot(path=out/'real_http_document.png', animations='disabled')
            page.locator('.nav-help').click(); expect(page.locator('#accountToggle')).to_be_visible(); page.locator('#accountToggle').click(); expect(page.locator('#logout')).to_be_visible(); page.locator('#logout').click(); expect(page.locator('#guestLogin')).to_be_visible(); expect(page.locator('#helpArticle')).to_be_visible(); expect(page.locator('#accountMenu')).to_be_hidden()
            assert not any(c['name']=='autodoc_session' for c in context.cookies())
            assert context.request.get(url+'/projects/tasks-demo/docs').status==401
            checks.append('logout removes cookie and private document remains protected')
            context.close(); assert not errors, errors
        finally:
            browser.close(); server.shutdown(); server.server_close(); thread.join(timeout=3); local_server.dispatch=previous
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'actual loopback HTTP and browser cookie jar; AI test double'},ensure_ascii=False,indent=2))

if __name__=='__main__':
    a=argparse.ArgumentParser(); a.add_argument('--output',type=Path,required=True); main(a.parse_args().output)

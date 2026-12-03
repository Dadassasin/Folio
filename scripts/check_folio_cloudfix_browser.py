# Браузерная проверка разметки документации.
"""Автономная базовая проверка обновлённой компоновки документа в Chromium."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from api_autodoc.analyzer import parse_spec,calculate
from api_autodoc.generator import render_html
from playwright.sync_api import sync_playwright,expect

def main(out):
    out.mkdir(parents=True,exist_ok=True)
    contract=parse_spec((Path(__file__).resolve().parents[1]/'api/tasks.yaml').read_bytes())
    doc=calculate(contract,[])
    ep=next(e for e in doc['endpoints'] if e['method']=='POST')
    ep['examples']=[{'status':201,'request':{'title':'Verified sample'},'response':{'id':1,'title':'Verified sample','items':list(range(35))},'validation':'valid'}]
    path=out/'document.html';path.write_text(render_html(doc,'OpenAPI'),encoding='utf-8')
    errors=[];requests=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
        page=browser.new_page(viewport={'width':1440,'height':1000},reduced_motion='reduce')
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:requests.append(r.url) if r.url.startswith(('http://','https://')) else None)
        page.set_content(path.read_text(encoding='utf-8'),wait_until='load')
        post=page.locator('[data-endpoint]').filter(has=page.locator('summary .http-method',has_text='POST')).first
        post.locator('summary').first.click()
        for tab in ('request','response','examples','activity'):
            post.locator(f'[data-ep-tab="{tab}"]').click()
            expect(post.locator(f'[data-ep-panel="{tab}"]')).to_be_visible()
            assert post.locator('[data-ep-panel]:visible').count()==1
            page.screenshot(path=out/f'{tab}.png')
        post.locator('[data-ep-tab="examples"]').click()
        expect(post.get_by_text('Verified sample',exact=False).first).to_be_visible()
        expand=post.locator('.doc-code-expand').last
        expect(expand).to_be_visible();expand.hover();assert expand.evaluate("e=>getComputedStyle(e).backgroundColor")=='rgb(54, 65, 58)';assert expand.evaluate("e=>getComputedStyle(e).color")=='rgb(255, 255, 255)';expand.click();expect(expand).to_have_attribute('aria-expanded','true');expand.click();expect(expand).to_have_attribute('aria-expanded','false')
        assert page.get_by_text('К началу документации',exact=True).count()==0
        assert page.get_by_text('Справочник',exact=True).count()==0
        assert page.locator('[data-copy-anchor]').count()==0
        anchor=post.get_attribute('id');page.locator(f'[data-endpoint-nav][href="#{anchor}"]').click();expect(post).to_have_attribute('open','')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors,errors
        assert not requests,requests
        browser.close()
    print('PASS: 4 tabs, real example, code expand/collapse, no obsolete navigation, desktop overflow, JS errors, external requests')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args().output)

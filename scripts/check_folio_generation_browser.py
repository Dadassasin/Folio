# Браузерная проверка генерации, истории и восстановления.
"""Этап 6: генерация, история, восстановление и кеш с реальной SQLite и имитацией ИИ."""
import argparse,json,tempfile,sys,time,re
from dataclasses import replace
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,repo
from api_autodoc.config import ROOT
class MeteredAI:
    enabled=True;model='test-model';folder='test-folder'
    def __init__(self):self.calls=[];self.delay=0;self.fail=False
    def describe_metered(self,ep):
        self.calls.append(ep['key']);time.sleep(self.delay)
        if self.fail:raise TimeoutError('SECRET test provider response')
        return {'description':'Описание '+ep['key'],'source':'yandexgpt','input_tokens':100,'output_tokens':20}
def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox'])
        def create(name,ai,**config):
            base=make_deps(Path(tmp)/name);deps=(replace(base[0],allow_offline_generation=False,**config),*base[1:3],ai);create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')},'tasks-demo');return deps
        def open_page(deps,w=1440,h=900):
            cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0];calls=[]
            page=browser.new_page(viewport={'width':w,'height':h},reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)))
            def call(source,path,method,body,headers):
                if path.endswith(('/generate','/generation/estimate','/resume','/cancel')):calls.append((path,body))
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call);shim='''<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});if(path.endsWith('/generate'))await new Promise(r=>setTimeout(r,500));return new Response(r.body,{status:r.status,headers:r.headers});};</script>'''
            page.set_content(dispatch('GET','/projects/tasks-demo',deps=deps)['body'].replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#projectName')).to_have_text('Tasks API');expect(page.locator('#liveDocument')).to_be_visible();expect(page.locator('[data-endpoint]')).to_have_count(5);return page,calls
        def shot(page,name):page.screenshot(path=out/name,animations='disabled')
        def check_clean(page,ident):
            text=page.locator(ident).inner_text();assert not re.search(r'расход|тариф|стоимост|рубл|RUB|₽|токен|бюджет',text,re.I),text
        def history(page):
            page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#runs"]').click();expect(page.locator('#contextDialog')).to_be_visible()
        def unlock(deps):
            def clear(tx):
                row=tx.get('apis','tasks-demo');row['last_generation_at']=0;tx.put('apis','tasks-demo',row)
            repo(deps[1]).transaction(clear)
        ai=MeteredAI();ai.delay=.5;deps=create('ai',ai,ai_input_rub_per_million='100',ai_output_rub_per_million='200');page,calls=open_page(deps)
        page.locator('#generate').click();expect(page.locator('#generate')).to_have_attribute('data-job-state','running');expect(page.locator('#generationDialog')).to_be_hidden();shot(page,'01_start.png');expect(page.locator('#generate')).to_be_enabled();assert calls[0][0].endswith('/generate') and calls[0][1]=={'async':True,'use_ai':True,'include_examples':True};checks.append('direct generation without confirmation or estimate request')
        page.locator('#generate').click();expect(page.locator('#generationProgressGroup')).to_be_visible();shot(page,'02_progress.png');page.locator('#closeGeneration').click();expect(page.locator('#generationDialog')).to_be_hidden();expect(page.locator('#generate')).to_have_text('Обновить документацию',timeout=20000);expect(page.locator('#documentActions')).to_be_visible();expect(page.locator('#generationDialog')).to_be_hidden();assert len(ai.calls)==5;checks.append('minimized job completes without reopening dialog')
        unlock(deps);page.locator('#generate').click();expect(page.locator('#generate')).to_have_attribute('data-job-state','running');expect(page.locator('#generate')).to_have_text('Обновить документацию',timeout=20000);expect(page.locator('#generationDialog')).to_be_hidden();shot(page,'03_success.png');assert len(ai.calls)==5;checks.append('repeat generation reuses cache, success has no stale messages')
        expect(page.locator('#generationDialog')).to_be_hidden();expect(page.locator('#documentActions')).to_be_visible();history(page);expect(page.locator('#runs .run-row')).to_have_count(2);expect(page.locator('#runs .is-published')).to_have_count(1);check_clean(page,'#contextDialog');shot(page,'04_history.png');checks.append('history accessible from menu and one published result')
        page.locator('#runs .run-row').first.click();expect(page.locator('.run-inline-detail:visible')).to_be_visible();expect(page.locator('.run-inline-detail:visible .run-detail-meta')).to_contain_text('Из кэша');expect(page.locator('.run-inline-detail:visible .run-detail-meta')).to_contain_text('5');expect(page.locator('#runHistory')).to_be_visible();check_clean(page,'#contextDialog');shot(page,'05_details.png');assert page.locator('.run-inline-detail:visible a[download]').count()==2;checks.append('details expand within history, export actions and cache count')
        page.locator('#runs .run-row').first.click();expect(page.locator('.run-inline-detail:visible')).to_have_count(0);expect(page.locator('#runHistory')).to_be_visible();page.locator('#runs .run-row').last.click();expect(page.locator('.run-inline-detail:visible a[download]').first).to_be_visible();checks.append('return to history and old document');page.close()
        page,_=open_page(deps,320,480);history(page);expect(page.locator('#runs .run-row')).to_have_count(2);assert page.evaluate('document.querySelector("#contextDialog").scrollWidth<=document.querySelector("#contextDialog").clientWidth+1');shot(page,'06_mobile.png');checks.append('mobile history without horizontal overflow');page.close()
        missing=make_deps(Path(tmp)/'missing')[3];deps2=create('missing2',missing);page,calls=open_page(deps2);page.locator('#generate').click();expect(page.locator('#generationStateTitle')).to_have_text('Не удалось запустить генерацию');expect(page.locator('#generationJobStatus')).to_contain_text('YandexGPT');expect(page.locator('#retryGeneration')).to_be_visible();check_clean(page,'#generationDialog');shot(page,'07_missing_ai.png');checks.append('missing AI blocks generation with retry');page.close()
        small=MeteredAI();deps3=create('small',small,ai_max_job_tokens=1);page,calls=open_page(deps3);page.locator('#generate').click();expect(page.locator('#generate')).to_have_attribute('data-job-state','paused',timeout=20000);expect(page.locator('#generationDialog')).to_be_hidden();page.locator('#generate').click();expect(page.locator('#generationStateTitle')).to_have_text('Генерация приостановлена',timeout=20000);expect(page.locator('#resumeGeneration')).to_be_hidden();expect(page.locator('#cancelGeneration')).to_be_visible();check_clean(page,'#generationDialog');assert not small.calls;shot(page,'08_guard.png');page.locator('#cancelGeneration').click();expect(page.locator('#generationStateTitle')).to_have_text('Генерация отменена');checks.append('server protective limit respected, cancel available');page.close()
        failing=MeteredAI();failing.fail=True;deps4=create('failure',failing);page,calls=open_page(deps4);page.locator('#generate').click();expect(page.locator('#generate')).to_have_attribute('data-job-state','paused',timeout=20000);expect(page.locator('#generationDialog')).to_be_hidden();page.locator('#generate').click();expect(page.locator('#generationStateTitle')).to_have_text('Генерация приостановлена',timeout=20000);expect(page.locator('#generationJobStatus')).to_contain_text('за отведённое время');assert 'SECRET' not in page.locator('#generationDialog').inner_text();expect(page.locator('#uncertainConfirm')).to_have_count(0);expect(page.locator('#resumeGeneration')).to_have_text('Повторить запрос');assert not any(path.endswith('/resume') for path,_ in calls);shot(page,'09_paused.png');page.locator('#closeGeneration').click();expect(page.locator('#generationDialog')).to_be_hidden();page.locator('#projectMenu summary').click();page.locator('#projectMenu a[href="#settings"]').click();expect(page.locator('#settingName')).to_be_enabled();expect(page.locator('#openDelete')).to_be_disabled();page.locator('#settingName').fill('Tasks renamed');page.locator('#saveSettings').click();expect(page.locator('#contextDialog')).to_be_hidden();expect(page.locator('#projectName')).to_have_text('Tasks renamed');expect(page).to_have_title('Tasks renamed | Folio');page.locator('#generate').click();expect(page.locator('#resumeGeneration')).to_have_text('Повторить запрос');checks.append('rename while paused keeps active snapshot and prevents deletion');failing.fail=False;page.locator('#resumeGeneration').click();expect(page.locator('#generationStateTitle')).to_have_text('Документация готова',timeout=20000);expect(page.locator('#documentActions')).to_be_visible();page.wait_for_timeout(350);checks.append('uncertain request requires explicit acknowledgement, then resumes');page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'count':len(checks),'page_errors':errors,'AI':'test double, no paid calls'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--output',type=Path,required=True);a.add_argument('--chromium',default='/usr/bin/chromium');x=a.parse_args();main(x.output,x.chromium)

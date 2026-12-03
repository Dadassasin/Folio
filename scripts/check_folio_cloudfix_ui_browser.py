# Браузерная проверка интерфейса облачной версии.
import argparse,sys,tempfile,yaml,secrets,traceback
from pathlib import Path
from datetime import datetime,timezone,timedelta
from dataclasses import replace
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root),str(root/'scripts')]
from check_folio_home_browser import make_deps
from check_folio_generation_browser import MeteredAI
from api_autodoc.platform import create_project,generate_project,ingest,repo
from api_autodoc.service import dispatch
from playwright.sync_api import sync_playwright,expect
parser=argparse.ArgumentParser(description='Browser audit on JSONPlaceholder 1.0.0 and 1.1.0 test specs');parser.add_argument('--spec',type=Path,required=True);parser.add_argument('--updated-spec',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();out=args.output;out.mkdir(parents=True,exist_ok=True);errors=[]
spec=args.spec.read_text(encoding='utf-8');spec2=args.updated_spec.read_text(encoding='utf-8')
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
    base=make_deps(Path(tmp));deps=(replace(base[0],proxy_enabled=True),*base[1:3],MeteredAI());pid='jsonplaceholder-demo';path='/projects/'+pid
    create_project(deps,{'yaml':spec,'capture_bodies':True},pid)
    now=datetime.now(timezone.utc); good={'userId':1,'title':'Folio cloud test','body':'Testing API documentation'};bad={'userId':'incorrect','title':12345}
    def log(i,method,route,status,req=None,res=None):
        d=dict(request_id=f'demo-{i:03d}',timestamp=(now-timedelta(minutes=(20-i)*3)).isoformat(),method=method,path=route,status_code=status,duration_ms=290+i*3.4)
        if req is not None:d['request_body']=req
        if res is not None:d['response_body']=res
        return d
    rows=[log(i,'GET','/posts/1',200,res={'id':1,**good}) if i%4 else log(i,'GET','/posts/999999',404,res={}) for i in range(1,15)]
    rows += [log(15,'GET','/posts',200,res=[{'id':i,**good} for i in range(1,12)]),log(16,'POST','/posts',201,good,{'id':101,**good}),log(17,'PATCH','/posts/1',200,{'title':'Updated'},{'id':1,**good,'title':'Updated'}),log(18,'DELETE','/posts/1',200,res={}),log(19,'POST','/posts',201,bad,{'id':101,**bad})]
    print('seed',ingest(deps,pid,rows,source='proxy'),flush=True)
    generate_project(deps,pid);rr=repo(deps[1]);
    def unlock(tx):
        a=tx.get('apis',pid);a['last_generation_at']=0;tx.put('apis',pid,a)
    rr.transaction(unlock);generate_project(deps,pid)
    cookie=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps)['headers']['Set-Cookie'].split(';')[0]
    browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
    def page_for(route,auth=True,standalone=False):
        p=browser.new_page(viewport={'width':1440,'height':1000},timezone_id='Europe/Moscow',reduced_motion='reduce');p.set_default_timeout(5000);p.on('pageerror',lambda e:errors.append(str(e)))
        def call(source,path,method,body,headers):
            r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
        p.expose_binding('folioDispatch',call)
        shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});return new Response(r.body,{status:r.status,headers:r.headers});};Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.copied=t}}});</script>"""
        h=dispatch('GET',route,headers={'Cookie':cookie} if auth else {},deps=deps)
        assert h['statusCode']==200,(route,h['statusCode']);p.set_content(h['body'] if standalone else h['body'].replace('</head>',shim+'</head>'),wait_until='load')
        if not standalone:expect(p.locator('#application')).to_be_visible(timeout=5000)
        return p
    def shot(p,name,sel=None):
        p.wait_for_timeout(150)
        if sel:p.locator(sel).screenshot(path=out/(name+'.png'),animations='disabled')
        else:p.screenshot(path=out/(name+'.png'),animations='disabled')
        print('shot',name,flush=True)
    def panel(p,key):
        p.evaluate('(x)=>location.hash=x',key);expect(p.locator('#contextDialog')).to_be_visible(timeout=5000)
    def tabs(p,prefix):
        post=p.locator('[data-endpoint]').filter(has=p.locator('summary .http-method',has_text='POST')).first
        if not post.evaluate('e=>e.open'):post.locator('summary').first.click()
        for tab in ('request','response','examples','activity'):
            btn=post.locator(f'[data-ep-tab="{tab}"]');btn.click();expect(post.locator(f'[data-ep-panel="{tab}"]')).to_be_visible();post.scroll_into_view_if_needed();assert post.locator('[data-copy-anchor]').count()==0;shot(p,prefix+'_'+tab)
    def document():
        p=page_for(path);expect(p.locator('#documentActions')).to_be_visible();expect(p.locator('[data-endpoint]')).to_have_count(5);shot(p,'01_documentation_overview');tabs(p,'02_documentation');p.close()
    def activity():
        p=page_for(path);p.locator('[data-tab=logs]').click();expect(p.locator('#logs tbody tr')).to_have_count(19);shot(p,'03_activity_overview');shot(p,'04_activity_chart','#activityTrend');p.locator('#activityTrend details').filter(has_text='Соответствие OpenAPI').locator('summary').click();shot(p,'05_contract_summary','#activityTrend');p.locator('#logs tbody tr').first.click();expect(p.locator('#requestDialog')).to_be_visible();shot(p,'06_contract_violations','#requestDialog');p.locator('#requestDialog .folio-dialog-body').evaluate('e=>e.scrollTop=e.scrollHeight');shot(p,'07_request_footer','#requestDialog');p.close()
    def history():
        p=page_for(path);panel(p,'runs');expect(p.locator('.run-row')).to_have_count(2);p.locator('.run-row:not(.is-published)').first.click();expect(p.locator('.restore-run')).to_be_visible();shot(p,'08_generation_history','#contextDialog');p.close()
    def comparison():
        p=page_for(path);panel(p,'spec');p.locator('#updateSourceText').click();data=yaml.safe_load(spec2);del data['paths']['/posts/{id}']['get']['responses']['404'];p.locator('#specText').fill(yaml.safe_dump(data,allow_unicode=True,sort_keys=False));expect(p.locator('#specComparison')).to_be_visible();assert p.locator('.comparison-method').last.evaluate('e=>getComputedStyle(e).borderBottomWidth')=='0px';assert p.locator('.comparison-group').last.evaluate('e=>getComputedStyle(e).borderTopWidth')=='1px';shot(p,'09_spec_comparison','#specComparison');p.close()
    def integration():
        p=page_for(path);panel(p,'integration');p.locator('#proxyTarget').fill('https://jsonplaceholder.typicode.com');p.locator('#enableProxy').click();expect(p.locator('#proxyConnected')).to_be_visible();p.locator('#proxyExample summary').click();shot(p,'10_proxy_example','#contextDialog');p.locator('#integrationDirectMode').click();p.locator('#directExample summary').click();shot(p,'11_direct_example','#contextDialog');p.close()
    def profile():
        for route,n in [(path,'12_profile_documentation'),('/','13_profile_home')]:
            p=page_for(route);expect(p.locator('#accountToggle')).to_be_visible();p.locator('#accountToggle').click();shot(p,n);p.close()
    def export():
        p=page_for(path+'/docs',standalone=True);tabs(p,'14_export_html');p.close()
    def public():
        token=secrets.token_urlsafe(32)
        def share(tx):
            a=tx.get('apis',pid);a['share_token']=token;tx.put('apis',pid,a)
        rr.transaction(share)
        p=page_for('/share/'+pid+'/'+token,auth=False,standalone=True);assert p.locator('[data-copy-anchor]').count()==0;shot(p,'15_public_documentation');p.close()
    for fn in (document,activity,history,comparison,integration,profile,export,public):
        try:fn()
        except Exception:traceback.print_exc();raise
    print('page errors',errors,flush=True);assert not errors;browser.close()

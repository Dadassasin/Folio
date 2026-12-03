# Браузерная проверка подключения API.
"""Браузерная регрессия реальной серверной проверки и создания проекта с изолированными локальными данными."""
import argparse,json,tempfile,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from check_folio_home_browser import make_deps
from api_autodoc.service import dispatch
from api_autodoc.config import ROOT
SPEC=(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')
def main(out,chromium):
    out.mkdir(parents=True,exist_ok=True);checks=[];errors=[]
    with tempfile.TemporaryDirectory() as tmp,sync_playwright() as p:
        deps=make_deps(Path(tmp));browser=p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox']);session=dispatch('POST','/api/session',{'token':'home-test-key'},deps=deps);cookie=session['headers']['Set-Cookie'].split(';')[0]
        def make(width=1440,height=900):
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1);page.on('pageerror',lambda e:errors.append(str(e)));state={'fail':False,'posts':0,'generations':0}
            def call(source,path,method,body,headers):
                if path=='/api/spec/validate' and state['fail']:return {'status':503,'body':json.dumps({'error':'Сервис временно недоступен'}),'headers':{'Content-Type':'application/json'}}
                if path=='/api/projects' and method=='POST':state['posts']+=1
                if path.endswith('/generate') and method=='POST':state['generations']+=1
                r=dispatch(method,path,body,{**headers,'Cookie':cookie},deps=deps);return {'status':r['statusCode'],'body':r['body'],'headers':r['headers']}
            page.expose_binding('folioDispatch',call)
            shim="""<script>window.fetch=async(path,o={})=>{const r=await window.folioDispatch(path,o.method||'GET',o.body?JSON.parse(o.body):null,o.headers||{});if(path==='/api/spec/validate'&&o.body.includes('Slow API'))await new Promise(r=>setTimeout(r,500));return new Response(r.body,{status:r.status,headers:r.headers});};</script>"""
            markup=dispatch('GET','/connect',deps=deps)['body'];page.set_content(markup.replace('</head>',shim+'</head>'),wait_until='load');expect(page.locator('#application')).to_be_visible();return page,state
        def shot(page,name):page.screenshot(path=out/name,animations='disabled',full_page=True)
        def upload(page,name,content):page.locator('#specFile').set_input_files({'name':name,'mimeType':'text/plain','buffer':content.encode()})
        page,state=make();expect(page.locator('#connectSubmit')).to_be_disabled();expect(page.locator('#validateSpec')).to_be_hidden();shot(page,'01_upload.png');checks.append('initial file mode')
        upload(page,'tasks.yaml',SPEC);expect(page.locator('#validation')).to_be_visible();expect(page.locator('#previewTitle')).to_have_text('Tasks API');expect(page.locator('#connectSubmit')).to_be_enabled();shot(page,'02_validated.png');checks.append('real YAML validation and preview')
        page.locator('#toggleConnectOptions').click();expect(page.locator('#name')).to_be_visible();shot(page,'03_options.png');checks.append('optional metadata')
        import yaml
        multi=yaml.safe_load(SPEC);multi['servers']=[{'url':'https://prod.example.test/v1'},{'url':'https://stage.example.test/v1'}]
        upload(page,'multi.yaml',yaml.safe_dump(multi));expect(page.locator('#serverChoice')).to_be_visible();page.locator('#serverChoice').select_option('https://stage.example.test/v1');expect(page.locator('#previewUrl')).to_have_text('https://stage.example.test/v1');expect(page.locator('#baseUrl')).to_have_value('https://stage.example.test/v1');shot(page,'08_multiple_servers.png');checks.append('multiple servers can be selected explicitly')
        multi['servers']=[{'url':'/v2'}];upload(page,'relative.yaml',yaml.safe_dump(multi));expect(page.locator('#previewUrl')).to_have_text('Не указан');page.locator('#advancedSpec > summary').click();page.locator('#specOrigin').fill('https://source.example.test/openapi.yaml');expect(page.locator('#previewUrl')).to_have_text('https://source.example.test/v2');shot(page,'09_relative_server.png');page.locator('#specOrigin').fill('');checks.append('relative server resolved from explicit source URL')
        upload(page,'broken.yaml','invalid: [');expect(page.locator('#connectFeedback')).to_have_attribute('data-kind','error');expect(page.locator('#connectSubmit')).to_be_disabled();expect(page.locator('#validation')).to_be_hidden();shot(page,'04_invalid.png');checks.append('bad file cannot be created')
        upload(page,'empty.yaml','');expect(page.locator('#connectFeedback')).to_contain_text('Файл пуст');upload(page,'wrong.txt',SPEC);expect(page.locator('#connectFeedback')).to_contain_text('YAML или JSON');upload(page,'large.yaml','x'*2000001);expect(page.locator('#connectFeedback')).to_contain_text('2 МБ');checks.append('empty, type and size limits')
        page.locator('#sourceText').click();page.locator('#specText').fill(SPEC);shot(page,'05_text.png');expect(page.locator('#validation')).to_be_visible();page.locator('#specText').fill(SPEC.replace('Tasks API','Notes API'));expect(page.locator('#connectSubmit')).to_be_disabled();page.locator('#sourceFile').click();page.locator('#sourceText').click();expect(page.locator('#specText')).to_have_value(SPEC.replace('Tasks API','Notes API'));checks.append('text draft preserved, stale validation invalidated')
        page.locator('#specText').fill(SPEC.replace('Tasks API','Slow API'));page.wait_for_timeout(400);page.locator('#specText').fill(SPEC.replace('Tasks API','Fast API'));expect(page.locator('#previewTitle')).to_have_text('Fast API');page.wait_for_timeout(650);expect(page.locator('#previewTitle')).to_have_text('Fast API');checks.append('out-of-order validation ignored')
        state['fail']=True;page.locator('#specText').fill(SPEC);expect(page.locator('#connectFeedback')).to_contain_text('Сервис временно');state['fail']=False;page.locator('#validateSpec').click();expect(page.locator('#validation')).to_be_visible();checks.append('server error and retry')
        
        if page.locator('#connectOptionsBody').is_hidden():page.locator('#toggleConnectOptions').click()
        page.locator('#name').fill('Folio Notes');page.locator('#baseUrl').fill('https://api.example.com');page.locator('#connectSubmit').click();expect(page.locator('#firstHeading')).to_have_text('Всё готово для создания документации',timeout=15000);assert state['posts']==1 and state['generations']==0;expect(page.locator('#firstGenerate')).to_have_attribute('href',__import__('re').compile(r'/projects/.+#generate$'));shot(page,'06_success.png');projects=json.loads(dispatch('GET','/api/projects',headers={'Cookie':cookie},deps=deps)['body'])['projects'];assert len(projects)==1 and projects[0]['name']=='Folio Notes' and projects[0]['documentation_state']=='missing';checks.append('real create, no paid call before confirmation, single submission');page.close()
        for width in [390,320,1024]:
            page,_=make(width,844);upload(page,'tasks.yaml',SPEC);expect(page.locator('#validation')).to_be_visible();assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            if width==390:shot(page,'07_mobile.png')
            page.close();checks.append(f'{width}px no overflow')
        page,state=make();external=yaml.safe_load(SPEC);external['paths']['/tasks']['get']['responses']['200']['content']={'application/json':{'schema':{'$ref':'schemas/item.yaml#/Item'}}}
        upload(page,'external.yaml',yaml.safe_dump(external));expect(page.locator('#validation')).to_be_visible();expect(page.locator('#previewWarnings')).to_contain_text('Не хватает связанных файлов')
        page.locator('#relatedGroup > summary').click();page.locator('#relatedFiles').set_input_files({'name':'item.yaml','mimeType':'text/plain','buffer':b'Item: {type: object, properties: {id: {type: integer}}}'})
        expect(page.locator('#relatedPaths input')).to_have_value('schemas/item.yaml');expect(page.locator('#validation')).to_be_visible();expect(page.locator('#previewWarnings')).not_to_contain_text('Не хватает связанных файлов');shot(page,'10_related_resolved.png');page.get_by_role('button',name='Удалить item.yaml').click();expect(page.locator('#previewWarnings')).to_contain_text('Не хватает связанных файлов');shot(page,'11_related_missing.png');page.locator('#relatedFiles').set_input_files({'name':'item.yaml','mimeType':'text/plain','buffer':b'Item: {type: object, properties: {id: {type: integer}}}'});expect(page.locator('#validation')).to_be_visible();expect(page.locator('#previewWarnings')).not_to_contain_text('Не хватает связанных файлов');checks.append('removal invalidates and re-add resolves automatically');page.locator('#connectSubmit').click();expect(page.locator('#connectSuccess')).to_be_visible();assert state['posts']==1;checks.append('related files uploaded, resolved and persisted')
        page.close()
        from unittest.mock import patch
        page,state=make()
        with patch('api_autodoc.spec_download.download',return_value=SPEC.encode()):
            page.locator('#urlImportGroup > summary').click();page.locator('#remoteSpecUrl').fill('https://example.org/tasks.yaml');page.locator('#fetchRemoteSpec').click();expect(page.locator('#validation')).to_be_visible();expect(page.locator('#previewTitle')).to_have_text('Tasks API');expect(page.locator('#connectSubmit')).to_be_enabled();shot(page,'12_url_import.png');checks.append('URL import populates editable validated draft')
        page.close()
        browser.close();assert not errors,errors
    print(json.dumps({'checks':checks,'page_errors':errors,'transport':'real Python dispatch, SQLite, simulated HTTP cookies'},ensure_ascii=False,indent=2))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('docs/stage8-screens'));parser.add_argument('--chromium',default='/usr/bin/chromium');args=parser.parse_args();main(args.output,args.chromium)

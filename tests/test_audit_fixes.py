# Автоматизированные проверки актуальности публикации и изменений настроек.
import copy
import json
import pytest
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.analyzer import parse_spec,calculate
from api_autodoc.contract import decorate_contract,curl_example
from api_autodoc.generator import render_html,render_markdown
from api_autodoc.platform import create_project,generate_project,update_spec,repo,project_view,APIError
from api_autodoc.service import dispatch


def contract():
    return {'openapi':'3.0.3','info':{'title':'Files API','version':'1.0'},
      'servers':[{'url':'https://{region}.example.test/v1','variables':{'region':{'default':'eu'}}}],
      'components':{'securitySchemes':{'Bearer':{'type':'http','scheme':'bearer'},'Key':{'type':'apiKey','in':'header','name':'X-Key'}}},
      'security':[{'Bearer':[]},{'Key':[]}],
      'paths':{'/files':{'post':{'summary':'Upload','description':'Полное описание загрузки файла.','tags':['Files'],
        'requestBody':{'required':True,'content':{'multipart/form-data':{'schema':{'type':'object','properties':{'file':{'type':'string','format':'binary'}}}}}},
        'responses':{'201':{'description':'Created'}}}},'/public':{'get':{'security':[],'responses':{'200':{'description':'OK'}}}}}}


@pytest.fixture
def deps(tmp_path):
    return Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,admin_token='audit-test-only',platform_enabled=True),SQLiteStore(tmp_path/'state.db'),LocalArtifacts(tmp_path/'objects'),AIDescriber()


def call(deps,method,path,body=None,admin=True):
    r=dispatch(method,path,body,{'X-Admin-Token':'audit-test-only'} if admin else {},deps=deps)
    return r['statusCode'],json.loads(r['body']) if r['headers'].get('Content-Type','').startswith('application/json') else r['body']


def test_publication_staleness_and_settings_change(deps):
    p=create_project(deps,{'spec':contract()});ident=p['api_id'];r=generate_project(deps,ident)
    assert project_view(repo(deps[1]),repo(deps[1]).get('apis',ident))['documentation_state']=='current'
    next_spec=contract();next_spec['info']['version']='2.0';next_spec['paths']['/new']={'get':{'responses':{}}}
    update_spec(deps,ident,{'spec':next_spec})
    view=project_view(repo(deps[1]),repo(deps[1]).get('apis',ident))
    assert view['documentation_state']=='stale' and view['version']=='2.0'
    assert view['published']['version']=='1.0' and view['published']['run_id']==r['run_id']
    assert call(deps,'GET',f'/projects/{ident}/docs',admin=False)[0]==401
    assert call(deps,'GET',f'/projects/{ident}/docs')[0]==200
    assert 'ingest_hash' not in json.dumps(view)


def test_settings_invalidate_published_snapshot(deps):
    p=create_project(deps,{'spec':contract()});ident=p['api_id'];generate_project(deps,ident)
    assert call(deps,'PATCH','/api/projects/'+ident,{'base_url':'https://other.example.test'})[0]==200
    assert call(deps,'GET','/api/projects/'+ident)[1]['documentation_state']=='stale'


def test_security_server_overrides_and_media_preserved():
    raw=contract();raw['paths']['/files']['post']['requestBody']['content']['application/json']={'schema':{'oneOf':[{'type':'string'},{'type':'integer'}],'nullable':True}}
    spec=parse_spec(json.dumps(raw));ep=spec['endpoints'][0]
    assert spec['servers'][0]['url']=='https://eu.example.test/v1'
    assert len(ep['security_options'])==2 and spec['endpoints'][1]['security_options']==[]
    assert {m['content_type'] for m in ep['request_details']['alternatives']}=={'application/json','multipart/form-data'}
    assert ep['request_details']['schema']['oneOf'][1]['type']=='integer'
    assert ep['request_details']['schema']['nullable'] is True
    curl=curl_example(ep,'https://custom.example.test')
    assert 'custom.example.test/files' in curl and 'Bearer YOUR_API_TOKEN' in curl and 'X-Key' not in curl
    ep['servers_override']=True;ep['servers']=[{'url':'https://operation.example.test'}]
    assert 'operation.example.test/files' in curl_example(ep,'https://custom.example.test')


def test_multipart_description_and_auth_reach_html_markdown():
    spec=parse_spec(json.dumps(contract()));doc=calculate(spec,[])
    html=render_html(doc,'Без ИИ');md=render_markdown(doc)
    assert 'Полное описание загрузки файла.' in html and 'Полное описание загрузки файла.' in md
    assert 'multipart/form-data' in html and '@/path/to/file' in html
    assert 'ИЛИ' in html and 'X-Key' in html and 'YOUR_API_TOKEN' in md
    assert 'Авторизация не требуется' in html


def test_stable_links_survive_operation_reordering():
    spec=parse_spec(json.dumps(contract()));a=decorate_contract(calculate(spec,[]));before={e['key']:e['anchor'] for e in a['endpoints']}
    spec['endpoints'].reverse();after=decorate_contract(calculate(spec,[]))
    assert before=={e['key']:e['anchor'] for e in after['endpoints']}


def test_yaml_diagnostics_include_position_without_source():
    with pytest.raises(ValueError) as exc:parse_spec('secret: [private-value')
    assert 'Строка' in str(exc.value) and 'столбец' in str(exc.value)
    assert 'private-value' not in str(exc.value)


def test_preview_does_not_save_and_guards_competing_spec_change(deps):
    p=create_project(deps,{'spec':contract()});base='/api/projects/'+p['api_id'];new=contract();new['info']['version']='2.0';new['paths']['/new']={'get':{'responses':{}}}
    status,preview=call(deps,'POST',base+'/spec/preview',{'spec':new})
    assert status==200 and preview['comparison']['added']==['GET /new']
    assert len(repo(deps[1]).list('specs',p['api_id']))==1
    update_spec(deps,p['api_id'],{'spec':new})
    assert call(deps,'POST',base+'/spec',{'spec':new,'expected_spec_id':preview['base_spec_id']})[0]==409


def test_import_preview_is_read_only_and_counts_invalid_duplicates(deps):
    p=create_project(deps,{'spec':contract()});base='/api/projects/'+p['api_id']
    row={'request_id':'same','timestamp':'2026-11-25T12:00:00Z','method':'GET','path':'/public','status_code':200,'duration_ms':1}
    status,result=call(deps,'POST',base+'/logs/preview',{'format':'json','content':json.dumps([row,row,{}])})
    assert status==200 and (result['valid'],result['skipped'],result['invalid'])==(1,1,1)
    assert not repo(deps[1]).list('logs',p['api_id'])
    assert call(deps,'GET',base)[1]['log_count']==0


def test_delete_removes_document_and_requires_admin(deps):
    p=create_project(deps,{'spec':contract()});ident=p['api_id'];base='/api/projects/'+ident;run=generate_project(deps,ident)
    assert call(deps,'DELETE',base,{'confirm':p['name']},admin=False)[0]==401
    assert call(deps,'DELETE',base,{'confirm':p['name']})[0]==200
    assert call(deps,'GET',f'/projects/{ident}/docs',admin=False)[0]==401
    assert call(deps,'GET',f'/projects/{ident}/docs')[0]==404
    assert call(deps,'POST',base+'/restore',{})[0]==404
    assert not (deps[2].root/'apis'/ident).exists()
    assert repo(deps[1]).get('apis',ident)['status']=='deleted'


def test_long_contract_text_is_retained_without_paid_model(deps):
    raw=contract();text='Полное описание. '*180;raw['paths']['/files']['post']['description']=text
    p=create_project(deps,{'spec':raw});run=generate_project(deps,p['api_id'])
    assert text in deps[2].get(run['html_key']).decode()
    assert text in deps[2].get(run['markdown_key']).decode()


def test_external_ref_is_reported_without_fetching():
    raw=contract();raw['paths']['/public']['get']['responses']['200']['content']={'application/json':{'schema':{'$ref':'https://private.invalid/schema'}}}
    spec=parse_spec(json.dumps(raw))
    assert any('Внешние' in x for x in spec['compatibility']['warnings'])
    assert 'unresolved_ref' in spec['endpoints'][1]['response_details'][0]['body']['schema']


def test_privacy_change_during_snapshot_prevents_job_claim(deps,monkeypatch):
    from api_autodoc import generation_jobs as jobs
    p=create_project(deps,{'spec':contract()});original=jobs.clean_snapshot
    def raced(*args):
        snapshot=original(*args)
        call(deps,'PATCH','/api/projects/'+p['api_id'],{'capture_bodies':True,'body_fields':['id']})
        return snapshot
    monkeypatch.setattr(jobs,'clean_snapshot',raced)
    with pytest.raises(APIError) as error:jobs.start_job(deps,p['api_id'],schedule=False)
    assert error.value.status==409
    assert not repo(deps[1]).get('apis',p['api_id']).get('active_job_id')


def test_security_and_optional_alternative_are_not_flattened():
    raw=contract();raw['paths']['/files']['post']['security']=[{'Bearer':[],'Key':[]},{}]
    ep=parse_spec(json.dumps(raw))['endpoints'][0]
    assert len(ep['security_options'][0])==2 and ep['security_options'][1]==[]
    assert 'Authorization' not in curl_example(ep,'https://example.test')
    html=render_html(calculate(parse_spec(json.dumps(raw)),[]),'Без ИИ')
    assert ' И ' in html and ' ИЛИ ' in html and 'без авторизации' in html


def test_schema_depth_limit_is_visible_not_silent():
    raw=contract();raw['components']['schemas']={'Node':{'type':'object','properties':{'next':{'$ref':'#/components/schemas/Node'}}}}
    raw['paths']['/public']['get']['responses']['200']['content']={'application/json':{'schema':{'$ref':'#/components/schemas/Node'}}}
    spec=parse_spec(json.dumps(raw))
    assert any('сокращено' in w for w in spec['compatibility']['warnings'])
    assert 'x-display-truncated' in json.dumps(spec)


def test_relative_method_server_does_not_silently_fall_back_to_root():
    raw=contract();raw['paths']['/files']['post']['servers']=[{'url':'/v2'}]
    ep=parse_spec(json.dumps(raw))['endpoints'][0]
    assert 'https://eu.example.test/v2/files' in curl_example(ep,'https://eu.example.test/v1')
    assert any('Относительные' in w for w in parse_spec(json.dumps(raw))['compatibility']['warnings'])


def test_migrated_spec_identifier_can_be_opened(deps):
    p=create_project(deps,{'spec':contract()});r=repo(deps[1]);metadata=r.get('specs',p['api_id'],p['active_spec_id'])
    metadata={**metadata,'spec_id':'legacy-1'}
    r.transaction(lambda tx:tx.put('specs',p['api_id'],metadata,'legacy-1'))
    assert call(deps,'GET',f'/projects/{p["api_id"]}/specs/legacy-1/openapi',admin=False)[0]==401
    status,body=call(deps,'GET',f'/projects/{p["api_id"]}/specs/legacy-1/openapi')
    assert status==200 and 'Files API' in body

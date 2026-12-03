# Автоматизированные проверки изолированности проектов и маршрутов.
import json
import threading
from pathlib import Path
from types import SimpleNamespace
import pytest
from api_autodoc.config import Config, ROOT
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch, cloud_handler
from api_autodoc.platform import repo, generate_project, analyze, APIError
from api_autodoc.migration import migrate


def spec(title='Users', prefix='/users'):
    return {'openapi':'3.0.3','info':{'title':title,'version':'1.0'},'paths':{
        prefix+'/me':{'get':{'summary':'Current user','responses':{'200':{'description':'OK'}}}},
        prefix+'/{id}':{'get':{'summary':'Get user','responses':{'200':{'description':'OK'},'404':{'description':'Missing'}}}}}}


@pytest.fixture
def system(tmp_path):
    store=SQLiteStore(tmp_path/'app.db');store.seed()
    files=LocalArtifacts(tmp_path/'files')
    files.put('openapi/products.yaml',(ROOT/'api/products.yaml').read_bytes())
    # Локальный HTTP по умолчанию запрещён в тестах независимо от пользовательского .env.
    # Тесты реального локального API явно разрешают его порт.
    return Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,admin_token='local-test-secret',proxy_local_port=0),store,files,AIDescriber()


def call(system,method,path,body=None,headers=None):
    return dispatch(method,path,body,{'X-Admin-Token':'local-test-secret',**(headers or {})},deps=system)


def data(response,status=200):
    assert response['statusCode']==status,response['body']
    return json.loads(response['body'])


def create(system,title='Users',prefix='/users',**settings):
    return data(call(system,'POST','/api/projects',{'spec':spec(title,prefix),**settings}),201)


def log(ident='one',path='/users/42',**kw):
    return {'request_id':ident,'timestamp':'2026-11-24T12:00:00Z','method':'GET','path':path,
            'status_code':200,'duration_ms':34.5,**kw}


def test_project_isolation_and_per_api_keys(system):
    a=create(system); b=create(system,'Tasks','/tasks')
    assert a['api_id']!=b['api_id']
    def send(api,key,row): return dispatch('POST',f'/api/projects/{api}/logs',row,{'X-Ingest-Key':key},deps=system)
    assert send(a['api_id'],b['ingest_key'],log())['statusCode']==403
    assert data(send(a['api_id'],a['ingest_key'],log()))['imported']==1
    assert data(send(a['api_id'],a['ingest_key'],log()))['skipped']==1
    assert data(send(b['api_id'],b['ingest_key'],log(path='/tasks/7')))['imported']==1
    assert data(call(system,'GET','/api/projects/'+a['api_id']))['log_count']==1
    assert data(call(system,'GET','/api/projects/'+b['api_id']))['log_count']==1
    assert dispatch('POST',f'/api/projects/{a["api_id"]}/generate',{}, {'X-Ingest-Key':a['ingest_key']},deps=system)['statusCode']==401
    assert 'ingest_hash' not in json.dumps(data(call(system,'GET','/api/projects')))


def test_routes_static_encoded_base_path_unknown_and_precision(system):
    a=create(system,base_url='https://api.example.com/v1')
    base='/api/projects/'+a['api_id']
    for item in [log('me','/v1/users/me/?token=secret'),log('encoded','/v1/users/%34%32'),log('unknown','/v1/other')]:
        data(call(system,'POST',base+'/logs',item))
    stats=data(call(system,'GET',base+'/stats'))
    routes={e['path']:e for e in stats['endpoints']}
    assert routes['/users/me']['count']==1 and routes['/users/{id}']['count']==1
    assert routes['/users/{id}']['avg_ms']==34.5
    assert stats['unknown_routes'][0]['path']=='/v1/other'
    assert 'secret' not in json.dumps(data(call(system,'GET',base+'/logs')))


@pytest.mark.parametrize('changes',[{'status_code':True},{'duration_ms':float('nan')},{'duration_ms':-1},
                                    {'timestamp':'2026-01-01'},{'method':'BAD'},{'path':'https://internal'},
                                    {'request_id':'../escape'},{'response_body':'x'*17000}])
def test_bad_logs_rejected(system,changes):
    a=create(system)
    result=data(call(system,'POST',f'/api/projects/{a["api_id"]}/logs',log(**changes)),400)
    assert result['invalid']==1


def test_bodies_default_metadata_and_opt_in_recursive_redaction(system):
    a=create(system)
    base='/api/projects/'+a['api_id']
    response={'id':1,'title':'Visible','profile':{'api-Key':'secret','name':'Person'},'Access_Token':'token'}
    data(call(system,'POST',base+'/logs',log(response_body=response)))
    assert json.loads(repo(system[1]).list('logs',a['api_id'])[0]['response_json']) is None
    data(call(system,'PATCH',base,{'capture_bodies':True,'body_fields':['id','title','profile','name','Access_Token','api-Key']}))
    data(call(system,'POST',base+'/logs',log('two',response_body=response)))
    saved=repo(system[1]).get('logs',a['api_id'],'two')['response_json']
    assert 'Visible' in saved and 'Person' in saved and 'secret' not in saved and '[REDACTED]' in saved
    assert '"token"' not in saved


@pytest.mark.parametrize('format,content',[
    ('json',json.dumps([log('j'),log('j'),{'bad':True}])),
    ('jsonl',json.dumps(log('j'))+'\n'+json.dumps(log('j'))+'\nBAD'),
    ('csv','request_id,timestamp,method,path,status_code,duration_ms\nj,2026-11-24T12:00:00Z,GET,/users/me,200,1.5\nj,2026-11-24T12:00:00Z,GET,/users/me,200,1.5\nbad,no,GET,/x,wrong,1'),
])
def test_import_formats_and_counts(system,format,content):
    a=create(system)
    result=data(call(system,'POST',f'/api/projects/{a["api_id"]}/logs/import',{'format':format,'content':content}))
    assert (result['imported'],result['skipped'],result['invalid'])==(1,1,1)


def test_batch_limits_and_concurrent_duplicates(system):
    a=create(system); path=f'/api/projects/{a["api_id"]}/logs/batch'
    assert call(system,'POST',path,{'logs':[log(str(i)) for i in range(101)]})['statusCode']==400
    results=[]
    threads=[threading.Thread(target=lambda:results.append(data(call(system,'POST',path,{'logs':[log()]})))) for _ in range(5)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert len(results)==5 and sum(x['imported'] for x in results)==1
    assert repo(system[1]).get('apis',a['api_id'])['log_count']==1


def test_individual_docs_empty_and_history_failure_preserves_previous(system,monkeypatch):
    a=create(system,'One'); b=create(system,'Two','/tasks')
    ar=generate_project(system,a['api_id']); br=generate_project(system,b['api_id'])
    assert ar['html_key']!=br['html_key'] and ar['requests']==0 and ar['ai_mode']=='off'
    assert 'One' in system[2].get(ar['html_key']).decode()
    assert 'Two' not in system[2].get(ar['html_key']).decode()
    assert 'Реальные примеры пока отсутствуют' in system[2].get(ar['html_key']).decode()
    repository=repo(system[1])
    def unlock(tx):
        p=tx.get('apis',a['api_id']); p['last_generation_at']=0; tx.put('apis',a['api_id'],p)
    repository.transaction(unlock)
    original=system[2].put
    def fail(key,*args,**kw):
        if key.endswith('documentation.md'): raise OSError('no space')
        return original(key,*args,**kw)
    monkeypatch.setattr(system[2],'put',fail)
    with pytest.raises(OSError): generate_project(system,a['api_id'])
    assert repository.get('apis',a['api_id'])['latest_run_id']==ar['run_id']
    assert repository.get('apis',a['api_id'])['generation_state']=='paused_error'
    assert dispatch('GET',f'/projects/{a["api_id"]}/docs',deps=system)['statusCode']==401
    assert call(system,'GET',f'/projects/{a["api_id"]}/docs')['statusCode']==200


def test_spec_versions_keep_raw_and_invalid_upload_does_not_change(system):
    a=create(system);base='/api/projects/'+a['api_id']
    raw='openapi: 3.0.3\ninfo: {title: Changed, version: 2.0}\npaths: {}\n'
    second=data(call(system,'POST',base+'/spec',{'yaml':raw,'author':'Owner'}))
    assert system[2].get(second['object_key'])==raw.encode()
    assert len(data(call(system,'GET',base+'/spec/versions'))['versions'])==2
    assert call(system,'POST',base+'/spec',{'yaml':'not OpenAPI'})['statusCode']==400
    assert data(call(system,'GET',base))['active_spec_id']==second['spec_id']


def test_sessions_csrf_admin_not_exposed_and_delete_confirm(system):
    login=data(dispatch('POST','/api/session',{'token':'local-test-secret'},deps=system))
    response=dispatch('POST','/api/session',{'token':'local-test-secret'},deps=system)
    cookie=response['headers']['Set-Cookie'].split(';')[0]
    assert 'HttpOnly' in response['headers']['Set-Cookie'] and 'local-test-secret' not in cookie
    headers={'Cookie':cookie}
    assert dispatch('POST','/api/projects',{'spec':spec()},headers,deps=system)['statusCode']==403
    headers['X-CSRF-Token']=data(dispatch('GET','/api/session',headers=headers,deps=system))['csrf']
    a=data(dispatch('POST','/api/projects',{'spec':spec()},headers,deps=system),201)
    base='/api/projects/'+a['api_id']
    assert call(system,'DELETE',base,{'confirm':'wrong'})['statusCode']==400
    assert data(call(system,'DELETE',base,{'confirm':a['name']}))['status']=='deleted'
    assert call(system,'POST',base+'/logs',log())['statusCode']==404
    for path in ('/','/connect','/projects/'+a['api_id']):
        html=dispatch('GET',path,deps=system)['body']
        assert 'local-test-secret' not in html and 'localStorage' not in html


def test_sqlite_migration_dry_run_retry_and_old_data_retained(system):
    data(call(system,'GET','/products'))
    from api_autodoc.generator import build_documentation
    build_documentation(system[1],system[2],AIDescriber())
    before=system[1]._read('SELECT * FROM request_logs')
    report=migrate(system,False)
    assert report['mode']=='dry-run' and repo(system[1]).get('apis','products-demo') is None
    result=migrate(system,True); again=migrate(system,True)
    assert result['status']=='verified' and again['new_logs']==0
    assert system[1]._read('SELECT * FROM request_logs')==before
    assert repo(system[1]).get('apis','products-demo')['log_count']==1
    assert dispatch('GET','/docs',deps=system)['statusCode']==401
    assert call(system,'GET','/docs')['statusCode']==200
    call(system,'GET','/products/12')
    assert repo(system[1]).get('apis','products-demo')['log_count']==2


def test_generation_lock_and_ai_cache(system):
    a=create(system,capture_bodies=True,body_fields=['title'])
    class AI:
        enabled=True; model='fake'; calls=0
        def describe(self,ep):
            self.calls+=1
            return 'Explanation', 'yandexgpt'
    ai=AI(); deps=(*system[:3],ai)
    generate_project(deps,a['api_id'])
    assert ai.calls==2
    with pytest.raises(APIError) as error: generate_project(deps,a['api_id'])
    assert error.value.status==429
    def clear(tx):
        p=tx.get('apis',a['api_id']);p['last_generation_at']=0;tx.put('apis',a['api_id'],p)
    repo(system[1]).transaction(clear)
    generate_project(deps,a['api_id'])
    assert ai.calls==2


def test_cloud_gateway_event_platform_project(monkeypatch,system):
    import api_autodoc.service as service
    monkeypatch.setattr(service,'dependencies',lambda:system)
    result=cloud_handler({'httpMethod':'POST','url':'/api/projects','headers':{'X-Admin-Token':'local-test-secret'},
                          'body':json.dumps({'spec':spec()})},None)
    a=data(result,201)
    event={'httpMethod':'GET','url':'/api/projects/'+a['api_id'],'path':'/api/projects/{api_id}',
           'pathParams':{'api_id':a['api_id']},'headers':{'X-Admin-Token':'local-test-secret'}}
    assert data(cloud_handler(event,None))['name']=='Users'


def test_ydb_additive_schema_and_parameterized_transactions():
    from api_autodoc.project_store import ProjectStore,schema
    ddl=schema(True)
    assert 'DROP ' not in ddl and 'DELETE ' not in ddl and 'PRIMARY KEY (api_id, id)' in ddl
    assert 'duration_ms Double' in ddl
    from contextlib import contextmanager
    calls=[]
    class TX:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        @contextmanager
        def execute(self,sql,params):
            calls.append((sql,params));yield []
        def commit(self): calls.append(('COMMIT',{}))
    fake=SimpleNamespace(retry_operation=lambda f,**kw:f(SimpleNamespace(transaction=lambda:TX())))
    r=ProjectStore(fake)
    r.transaction(lambda tx:tx.put('apis','safe-id',{'api_id':'safe-id','name':"' injection"}))
    assert 'DECLARE $p0 AS Utf8' in calls[0][0]
    assert 'injection' not in calls[0][0] and 'injection' in calls[0][1]['$p1']


def test_gateway_templates_include_new_and_legacy_routes_without_secrets():
    import yaml
    for file in ('infrastructure/gateway.template.yaml','tests/fixtures/gateway.example.yaml'):
        text=(ROOT/file).read_text(encoding='utf-8')
        gateway=yaml.safe_load(text)
        ids=[]
        for path in ('/','/api/projects','/api/projects/{api_id}/logs','/api/projects/{api_id}/generate',
                     '/projects/{api_id}/docs','/products','/docs','/docs.md'):
            assert path in gateway['paths']
        for group in gateway['paths'].values():
            for method,operation in group.items():
                if method=='parameters':continue
                ids.append(operation['operationId'])
                assert operation['x-yc-apigateway-integration']['payload_format_version']=='0.1'
                assert 'security' not in operation
        assert len(ids)==len(set(ids))
        assert 'AWS_SECRET_ACCESS_KEY' not in text
    generated=(ROOT/'tests/fixtures/gateway.example.yaml').read_text(encoding='utf-8')
    assert '__API_FUNCTION_ID__' not in generated and 'exampleapifunction01' in generated and 'exampleoldfunction01' not in generated


def test_generic_ai_examples_keep_allowed_non_product_fields(monkeypatch):
    import sys
    from api_autodoc.analyzer import parse_spec,calculate
    from api_autodoc.ai import AIDescriber
    ep=calculate(parse_spec(json.dumps(spec())),[])['endpoints'][0]
    ep['_body_fields']=['title','api_key']
    ep['examples']=[{'status':200,'request':None,'response':{'title':'A real title','api_key':'not-to-send'}}]
    captured={}
    def completion(**kw):
        captured.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=__import__("json").dumps({"api_overview":"", "description":'Description', **{k: [] for k in ("parameters", "request_fields", "responses", "response_fields", "example_explanations", "observations")}}, ensure_ascii=False)))])
    monkeypatch.setitem(sys.modules,'openai',SimpleNamespace(OpenAI=lambda **kw:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))))
    AIDescriber('fake','folder').describe(ep)
    value=captured['messages'][1]['content']
    assert 'A real title' in value and 'not-to-send' not in value and '[REDACTED]' in value


def test_private_document_and_spec_access(system):
    from dataclasses import replace
    private=(replace(system[0],public_documents=False),*system[1:])
    a=create(private);generate_project(private,a['api_id'])
    base=f'/projects/{a["api_id"]}'
    for path in (base+'/docs',base+'/docs.md',base+'/openapi'):
        assert dispatch('GET',path,deps=private)['statusCode']==401
        assert call(private,'GET',path)['statusCode']==200


def test_delete_clears_only_selected_project_and_rejects_old_key(system):
    a=create(system); b=create(system,'Other','/other')
    base='/api/projects/'+a['api_id']; other='/api/projects/'+b['api_id']
    data(call(system,'POST',base+'/logs',log()))
    data(call(system,'POST',other+'/logs',log(path='/other/me')))
    generate_project(system,a['api_id']); result=generate_project(system,b['api_id'])
    assert data(call(system,'DELETE',base,{'confirm':a['name']}))['status']=='deleted'
    repository=repo(system[1]); assert set(repository.get('apis',a['api_id']))=={'api_id','status','deleted_at'}
    for table in ('specs','runs','logs','stats'): assert not repository.list(table,a['api_id'])
    assert not (system[2].root/'apis'/a['api_id']).exists()
    assert system[2].get(result['html_key'])
    assert repository.list('logs',b['api_id'])
    assert dispatch('POST',base+'/logs',log(),{'X-Ingest-Key':a['ingest_key']},deps=system)['statusCode']==404
    assert {p['api_id'] for p in data(call(system,'GET','/api/projects'))['projects']}=={b['api_id']}
    assert data(call(system,'DELETE',base,{'confirm':a['name']}))['status']=='deleted'


def test_delete_retry_after_storage_failure(system,monkeypatch):
    a=create(system); base='/api/projects/'+a['api_id']; original=system[2].delete_prefix
    def fail(prefix): raise OSError('internal details')
    monkeypatch.setattr(system[2],'delete_prefix',fail)
    assert call(system,'DELETE',base,{'confirm':a['name']})['statusCode']==503
    assert call(system,'GET',base)['statusCode']==404
    assert call(system,'PATCH',base,{'name':'Changed'})['statusCode']==404
    assert data(call(system,'GET','/api/projects'))['projects'][0]['status']=='deleting'
    monkeypatch.setattr(system[2],'delete_prefix',original)
    assert data(call(system,'DELETE',base,{'confirm':a['name']}))['status']=='deleted'


def test_delete_blocked_by_job_or_writer(system):
    from api_autodoc.project_deletion import object_writer
    from api_autodoc.generation_jobs import start_job,control
    a=create(system); base='/api/projects/'+a['api_id']; confirmation={'confirm':a['name']}
    with object_writer(system,a['api_id']):
        assert call(system,'DELETE',base,confirmation)['statusCode']==409
    job=start_job(system,a['api_id'],schedule=False)
    assert call(system,'DELETE',base,confirmation)['statusCode']==409
    control(system,a['api_id'],job['job_id'],'cancel')
    assert data(call(system,'DELETE',base,confirmation))['status']=='deleted'


def test_s3_delete_versions_and_markers_scoped():
    from api_autodoc.artifacts import S3Artifacts
    from unittest.mock import Mock
    files=S3Artifacts.__new__(S3Artifacts);files.bucket='test-bucket';files.s3=Mock()
    files.s3.get_bucket_versioning.return_value={'Status':'Enabled'}
    files.s3.list_object_versions.side_effect=[{'Versions':[{'Key':'apis/demo/a','VersionId':'v1'}], 'DeleteMarkers':[{'Key':'apis/demo/b','VersionId':'v2'}]},{}]
    files.s3.delete_objects.return_value={}
    files.delete_prefix('apis/demo/')
    files.s3.delete_objects.assert_called_once_with(Bucket='test-bucket',Delete={'Objects':[{'Key':'apis/demo/a','VersionId':'v1'},{'Key':'apis/demo/b','VersionId':'v2'}],'Quiet':True})
    with pytest.raises(ValueError): files.delete_prefix('apis/')
    files.s3.list_object_versions.side_effect=[{'Versions':[{'Key':'apis/other/a','VersionId':'v3'}]}]
    with pytest.raises(RuntimeError): files.delete_prefix('apis/demo/')

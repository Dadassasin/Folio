# Автоматизированные проверки облачной конфигурации и OAuth.
import sys
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from api_autodoc.config import ROOT,Config
from api_autodoc.service import cloud_headers
from test_yandex_id import oauth_system, start
from test_platform import system
sys.path.insert(0,str(ROOT/'scripts'))
from preflight import check_gateway,check_package
from cloud_common import validate_cloud
from check_cloud_connections import check_database,check_storage


def test_gateway_includes_oauth_and_matches_worker(tmp_path):
    import shutil
    (tmp_path/'api').mkdir()
    (tmp_path/'infrastructure').mkdir()
    shutil.copyfile(ROOT/'api/platform.yaml',tmp_path/'api/platform.yaml')
    shutil.copyfile(ROOT/'infrastructure/gateway.template.yaml',tmp_path/'infrastructure/gateway.template.yaml')
    shutil.copyfile(ROOT/'tests/fixtures/gateway.example.yaml',tmp_path/'infrastructure/gateway.generated.yaml')
    assert check_gateway(root=tmp_path,generator_id='examplegenerator001')>=82
    with pytest.raises(ValueError):check_gateway(root=tmp_path,generator_id='exampleapifunction01')


def test_gateway_multivalue_cookie_callback(oauth_system,monkeypatch):
    from api_autodoc import service,yandex_id
    q,h=start(oauth_system)
    monkeypatch.setattr(service,'dependencies',lambda:oauth_system)
    monkeypatch.setattr(yandex_id,'request_json',lambda *a,**kw:{'access_token':'token','client_id':'folio-client','id':'111'})
    r=service.cloud_handler({'httpMethod':'GET','url':'/auth/yandex/callback','headers':{'Cookie':'other=1'},'multiValueHeaders':{'Cookie':['other=1',h['Cookie']]},'queryStringParameters':{'state':q['state'][0],'code':'one'}},None)
    assert r['statusCode']==303 and r['headers']['Location']=='/' and len(r['multiValueHeaders']['Set-Cookie'])==2


def test_cloud_header_variants():
    assert cloud_headers({'cookies':['a=1','b=2'],'headers':{'Content-Type':'x'}})=={'content-type':'x','cookie':'a=1; b=2'}
    assert cloud_headers({'headers':{'Cookie':'a=1'}})=={'cookie':'a=1'}


def test_cloud_config_rejects_wrong_origin_and_placeholder(monkeypatch):
    monkeypatch.setenv('AWS_ACCESS_KEY_ID','mock-access-key');monkeypatch.setenv('AWS_SECRET_ACCESS_KEY','mock-secret-key')
    cfg=Config(db_backend='ydb',storage_backend='s3',platform_enabled=True,ydb_endpoint='grpcs://ydb.serverless.yandexcloud.net:2135',ydb_database='/ru-central1/test/db',s3_bucket='mockbucket',admin_token='a'*40,session_secret='s'*40,ai_api_key='mock-key',ai_folder_id='folder',generator_function_id='function123456',platform_base_url='https://gateway.example',proxy_local_port=0,yandex_id_enabled=True,yandex_id_client_id='client',yandex_id_client_secret='mock-client-secret',yandex_id_redirect_uri='https://gateway.example/auth/yandex/callback')
    assert validate_cloud(cfg)=='https://gateway.example'
    for altered in (replace(cfg,platform_base_url='http://gateway.example'),replace(cfg,yandex_id_redirect_uri='https://other.example/auth/yandex/callback'),replace(cfg,ai_api_key='REPLACE'),replace(cfg,platform_enabled=False),replace(cfg,s3_endpoint='https://other.example')):
        with pytest.raises(ValueError):validate_cloud(altered)


def test_read_only_database_checks():
    store=Mock();store._run.side_effect=lambda sql:[{'id':'001-project-store'},{'id':'002-server-auth'}] if 'migrations' in sql else []
    check_database(store)
    assert all(c.args[0].startswith('SELECT') for c in store._run.call_args_list)
    store._run.side_effect=None;store._run.return_value=[]
    with pytest.raises(RuntimeError):check_database(store)


def test_storage_read_only_and_broad_acl_rejected():
    s=Mock();s.get_bucket_acl.return_value={'Grants':[]};s.list_objects_v2.return_value={'Contents':[{'Key':'mock'}]}
    check_storage(SimpleNamespace(s3=s,bucket='mock'))
    s.head_object.assert_called_once_with(Bucket='mock',Key='mock')
    assert not s.put_object.called and not s.delete_object.called
    s.get_bucket_acl.return_value={'Grants':[{'Grantee':{'URI':'http://acs.amazonaws.com/groups/global/AllUsers'}}]}
    with pytest.raises(RuntimeError):check_storage(SimpleNamespace(s3=s,bucket='mock'))


def test_smoke_read_write_and_generate_with_test_transport(system,monkeypatch):
    from smoke_cloud import smoke
    from api_autodoc.service import dispatch
    from test_generation_jobs import MeteredAI, drain
    system=(*system[:3],MeteredAI())
    monkeypatch.setattr("api_autodoc.job_dispatch.dispatch", lambda deps,api,job,ticket:drain(deps,api,job))
    # Реальные обработчики приложения и SQLite, без вызовов провайдера.
    class Client:
        base='https://test.example'
        def request(self,method,path,expected,admin=False,payload=None,ingest=None):
            r=dispatch(method,path,payload,{'X-Admin-Token':system[0].admin_token} if admin else {'X-Ingest-Key':ingest} if ingest else {},deps=system)
            assert r['statusCode'] in expected
            return r['body'].encode(),r['headers']
        def obj(self,*a,**kw):
            import json
            return json.loads(self.request(*a,**kw)[0])
    smoke(Client())
    smoke(Client(),write=True)
    smoke(Client(),write=True,generate=True)
    assert len(system[3].calls)==1
    from api_autodoc.platform import repo,all_projects
    assert all(p['status']=='deleted' for p in all_projects(repo(system[1])))


def test_cloud_generation_always_queues_small_project(system,monkeypatch):
    from api_autodoc.platform import create_project
    from api_autodoc.service import dispatch
    from test_platform import spec
    from api_autodoc import generation_jobs
    project=create_project(system,{'spec':spec()})
    cfg=replace(system[0],db_backend='ydb')
    mock=Mock(return_value={'status':'queued'})
    monkeypatch.setattr(generation_jobs,'start_job',mock)
    r=dispatch('POST','/api/projects/'+project['api_id']+'/generate',{'async':False},{'X-Admin-Token':cfg.admin_token},deps=(cfg,*system[1:]))
    assert r['statusCode']==202 and mock.called

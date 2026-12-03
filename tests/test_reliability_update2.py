# Автоматизированные проверки отказов базы и хранилища и страниц ошибок.
"""Имитация сбоев без обращения к действующим облачным сервисам."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
import yaml
from api_autodoc.artifacts import S3Artifacts
from api_autodoc.resilience import StorageUnavailable
from api_autodoc.error_pages import error_page
from api_autodoc.service import dispatch, cloud_handler, cloud_response
from test_platform import system, create, call, data

@pytest.mark.parametrize('status',[403,404,500,502,503,504])
def test_error_page_uniform_light_without_footer(status):
    page=error_page(status)
    assert page['statusCode']==status and '<footer' not in page['body']
    assert 'prefers-color-scheme' not in page['body'] and 'HTTP '+str(status) in page['body']
    assert page['headers']['Cache-Control']=='no-store'

@pytest.mark.parametrize('code',[403,429,500,503])
def test_storage_dependency_errors_are_scoped(code):
    class ClientError(Exception):
        response={'ResponseMetadata':{'HTTPStatusCode':code}}
    s=S3Artifacts('private-bucket','endpoint');s.s3=Mock();s.s3.get_object.side_effect=ClientError('private-details')
    with pytest.raises(StorageUnavailable,match='Object Storage unavailable'):s.get('key')
    assert s.s3.get_object.call_count==1

def test_missing_object_is_not_service_outage():
    class ClientError(Exception):response={'Error':{'Code':'NoSuchKey'},'ResponseMetadata':{'HTTPStatusCode':404}}
    s=S3Artifacts('private-bucket','endpoint');s.s3=Mock();s.s3.get_object.side_effect=ClientError()
    with pytest.raises(FileNotFoundError):s.get('key')

def test_storage_failure_leaves_session_home_and_projects_available(system,monkeypatch):
    p=create(system)
    def fail(*args):raise StorageUnavailable('private-details')
    monkeypatch.setattr(system[2],'get',fail)
    result=call(system,'GET','/projects/'+p['api_id']+'/openapi',headers={'Accept':'application/json'})
    assert result['statusCode']==503 and json.loads(result['body'])['code']=='storage_unavailable'
    assert 'private-details' not in result['body']
    assert call(system,'GET','/help')['statusCode']==200
    assert call(system,'GET','/ready')['statusCode']==200
    assert len(data(call(system,'GET','/api/projects'))['projects'])==1
    assert data(call(system,'GET','/api/projects/'+p['api_id']))['storage_unavailable'] is True

def test_config_failure_and_liveness(monkeypatch):
    import api_autodoc.service as service
    def fail():raise ValueError('secret details')
    monkeypatch.setattr(service,'dependencies',fail)
    assert dispatch('GET','/health')['statusCode']==200
    r=dispatch('GET','/',headers={'Accept':'text/html'});assert r['statusCode']==503 and 'secret details' not in r['body']
    r=dispatch('GET','/api/session');assert json.loads(r['body'])['code']=='configuration_unavailable'

def test_size_limit_utf8_and_no_false_mutation_failure(monkeypatch):
    from api_autodoc import service
    monkeypatch.setattr(service,'dispatch',Mock(side_effect=AssertionError('must not dispatch')))
    r=cloud_handler({'httpMethod':'POST','url':'/api/projects','body':'я'*1200001},None)
    assert r['statusCode']==413
    body={'statusCode':200,'body':'я'*1200001,'headers':{}}
    assert cloud_response(body,'GET','/api/projects',{})['statusCode']==413
    assert cloud_response(body,'POST','/api/projects',{}) is body

def test_malformed_project_does_not_break_other_projects(system):
    p=create(system)
    from api_autodoc.project_access import repo
    repo(system[1]).transaction(lambda tx:tx.put('apis','bad-project',{'api_id':'bad-project','name':None,'status':'active'}))
    result=data(call(system,'GET','/api/projects'))
    assert result['partial'] and [r['api_id'] for r in result['projects']]==[p['api_id']]

def test_static_build_preserves_sensitive_routes_and_hashes(tmp_path):
    from scripts.build_static_frontend import build,PAGES,PROJECT_ROUTES
    root=Path(__file__).resolve().parents[1]
    before=yaml.safe_load((root/'tests/fixtures/gateway.example.yaml').read_text())
    manifest=build('folio-test-ui',tmp_path,yandex_id=True,access_code=False,base_gateway=root/'tests/fixtures/gateway.example.yaml')
    after=yaml.safe_load((tmp_path/'Gateway.static.yaml').read_text())
    assert set(before['paths'])==set(after['paths'])
    for path,group in before['paths'].items():
        for method,op in group.items():
            new=after['paths'][path][method]
            if method=='get' and path in set(PAGES)|set(PROJECT_ROUTES):
                assert new['x-yc-apigateway-integration']['type']=='object_storage'
                assert new['x-yc-apigateway-integration']['object'] in manifest['objects']
            else:assert new==op
    for key,digest in manifest['objects'].items():
        content=(tmp_path/'objects'/key).read_bytes();assert hashlib.sha256(content).hexdigest()==digest
        assert len(content)<2400000 and b'local-test-secret' not in content
    project=(tmp_path/'objects'/manifest['prefix']/'project-overview.html').read_text()
    assert 'const apiId=actualId' in project and 'const verifiedShell=false' in project
    assert 'const yandexIdEnabled=true,accessCodeEnabled=false' in project

def test_cold_import_failure_uses_standalone_page(monkeypatch):
    import builtins,index
    original=builtins.__import__
    def fail(name,*args,**kwargs):
        if name=='api_autodoc.service':raise ImportError('private-details')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',fail)
    r=index.handler({'httpMethod':'GET','url':'/','headers':{'Accept':'text/html'}},None)
    assert r['statusCode']==503 and 'Сервис временно недоступен' in r['body'] and 'private-details' not in r['body']
    r=index.handler({'httpMethod':'GET','url':'/api/session'},None)
    assert r['statusCode']==503 and json.loads(r['body'])['code']=='configuration_unavailable'

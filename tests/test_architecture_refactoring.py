# Автоматизированные проверки маршрутизации и архитектурных регрессий.
"""Регрессионные случаи, обнаруженные при аудите архитектуры редакции 8."""
import ast
from dataclasses import replace
from pathlib import Path

import pytest

from api_autodoc.artifacts import S3Artifacts
from api_autodoc.dependencies import as_dependencies
from api_autodoc.document_delivery import artifact_response
from api_autodoc.generation_jobs import start_job
from api_autodoc.ingestion import match_route
from api_autodoc.platform import APIError, generate_project, update_spec
from api_autodoc.service import dispatch
from test_platform import system, call, create, data, spec


def test_embedded_route_parameters_and_static_precedence():
    routes = {'endpoints': [{'method': 'GET', 'path': path} for path in (
        '/files/{name}', '/files/{name}.json', '/files/report.json', '/files/{name}.xml')]}
    assert match_route('GET','/v1/files/report.json',routes,'https://example.test/v1') == '/files/report.json'
    assert match_route('GET','/files/other.json',routes) == '/files/{name}.json'
    assert match_route('GET','/files/other.xml',routes) == '/files/{name}.xml'
    assert match_route('GET','/files/a%20b.json',routes) == '/files/{name}.json'
    assert match_route('GET','/files/nested/other.json',routes) is None


def test_public_contract_hides_source_examples_and_defaults(system):
    raw=spec()
    schema={'type':'object','properties':{'password':{'type':'string','example':'DONT_SHOW_ABC123','default':'DONT_SHOW_DEF456'},'title':{'type':'string','example':'DONT_SHOW_TITLE789'},'example':{'type':'string'}}}
    raw['paths']['/users/me']['get']['responses']['200']['content']={'application/json':{'schema':schema,'example':{'password':'DONT_SHOW_RESPONSE'}}}
    project=data(call(system,'POST','/api/projects',{'spec':raw}),201)
    aid=project['api_id'];generate_project(system,aid)
    private=call(system,'GET','/projects/'+aid+'/docs')['body']
    assert 'DONT_SHOW_ABC123' in private
    token=data(call(system,'POST','/api/projects/'+aid+'/share',{'mode':'enable'}))['token']
    response=dispatch('GET','/share/'+aid+'/'+token,deps=system)
    assert response['statusCode']==200
    assert 'DONT_SHOW_' not in response['body']
    assert 'password' in response['body'] and 'title' in response['body']


def object_keys(system):
    return {p.relative_to(system[2].root).as_posix() for p in system[2].root.rglob('*') if p.is_file()}


def test_rejected_spec_and_duplicate_job_leave_no_new_objects(system):
    aid=create(system)['api_id'];before=object_keys(system)
    with pytest.raises(ValueError):update_spec(system,aid,{'spec':spec(),'author':'x'*201})
    assert object_keys(system)==before
    start_job(system,aid,schedule=False);before=object_keys(system)
    with pytest.raises(APIError) as error:start_job(system,aid,schedule=False)
    assert error.value.status==409
    assert object_keys(system)==before


def test_large_signed_download_preserves_content_disposition(system):
    class S3:
        def generate_presigned_url(self,operation,Params,ExpiresIn):
            assert operation=='get_object' and ExpiresIn==300
            assert Params['ResponseContentDisposition']=='attachment; filename="api.yaml"'
            return 'https://example.invalid/signed'
    backend=S3Artifacts.__new__(S3Artifacts);backend.bucket='private';backend.s3=S3()
    key='apis/test/large.yaml';system[2].put(key,b'x'*310000)
    system[2].download_url=backend.download_url
    cloud=(replace(system[0],db_backend='ydb'),*system[1:])
    response=artifact_response(cloud,key,'application/yaml',{'Content-Disposition':'attachment; filename="api.yaml"'})
    assert response['statusCode']==302


def test_named_dependencies_preserve_tuple_compatibility(system):
    deps=as_dependencies(system)
    assert deps.config is system[0] and deps.store is system[1] and deps.artifacts is system[2] and deps.ai is system[3]
    assert tuple(deps)==system


def test_internal_import_graph_is_acyclic():
    root=Path(__file__).resolve().parents[1]/'api_autodoc'
    graph={p.stem:set() for p in root.glob('*.py')}
    for p in root.glob('*.py'):
        for n in ast.walk(ast.parse(p.read_text(encoding='utf-8'))):
            if isinstance(n,ast.ImportFrom) and n.level==1 and n.module in graph:graph[p.stem].add(n.module)
    visiting=set();done=set()
    def visit(name):
        assert name not in visiting, f'Import cycle through {name}'
        if name in done:return
        visiting.add(name)
        for dependency in graph[name]:visit(dependency)
        visiting.remove(name);done.add(name)
    for name in graph:visit(name)

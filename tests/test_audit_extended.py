# Автоматизированные проверки расширенных сценариев проверки API.
"""Регрессионные проверки, добавленные при независимом аудите проекта."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_autodoc.config import ROOT, Config
from api_autodoc.analyzer import parse_spec, calculate
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts, S3Artifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch, cloud_handler


@pytest.fixture
def system(tmp_path):
    store = SQLiteStore(tmp_path / 'audit.db')
    store.seed()
    artifacts = LocalArtifacts(tmp_path / 'objects')
    artifacts.put('openapi/products.yaml', (ROOT / 'api' / 'products.yaml').read_bytes())
    cfg = Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,db_backend='sqlite', storage_backend='local',
                 sqlite_path=str(tmp_path / 'audit.db'),
                 artifacts_dir=str(tmp_path / 'objects'), admin_token='audit-local-token',
                 ai_api_key='', ai_folder_id='')
    return (cfg, store, artifacts, AIDescriber())


def test_openapi_nested_schemas_and_response_details():
    doc = parse_spec((ROOT / 'api' / 'products.yaml').read_bytes())
    post = next(e for e in doc['endpoints'] if e['method'] == 'POST')
    body = post['request_details']['schema']
    assert body['properties']['name']['type'] == 'string'
    assert body['properties']['price']['minimum'] == 0
    assert 'name' in body['required']
    answer = next(x for x in post['response_details'] if x['status'] == '201')
    props = answer['body']['schema']['properties']
    assert {'id', 'name', 'price'}.issubset(props)


def test_actual_status_distribution_and_coverage(system):
    dispatch('GET', '/products/12', deps=system)
    dispatch('GET', '/products/bad', deps=system)
    dispatch('POST', '/generate', headers={'X-Admin-Token':'audit-local-token'}, deps=system)
    html = system[2].get('generated/latest.html').decode('utf-8')
    md = system[2].get('generated/latest.md').decode('utf-8')
    assert 'Фактические HTTP-статусы:' in html
    assert '200: 1' in html and '404: 1' in html
    assert 'Тело запроса:' in md
    assert 'Покрытие методов запросами' not in html and 'Покрытие методов запросами' not in md


def test_admin_spec_upload_rebuild_and_clear_stale_stats(system):
    dispatch('GET', '/products/12', deps=system)
    dispatch('POST', '/generate', headers={'X-Admin-Token':'audit-local-token'}, deps=system)
    assert len(system[1].list_stats()) == 4
    new_spec = {
        'openapi':'3.0.3', 'info':{'title':'Other API', 'version':'2.0.0'},
        'paths':{'/widgets':{'get':{'summary':'Получить виджеты',
                                   'responses':{'200':{'description':'OK'}}}}}
    }
    assert dispatch('POST','/spec',{'spec':new_spec},deps=system)['statusCode'] == 403
    response = dispatch('POST','/spec',{'spec':new_spec},
                        headers={'X-Admin-Token':'audit-local-token'},deps=system)
    assert response['statusCode'] == 200
    assert json.loads(response['body'])['version'] == '2.0.0'
    assert dispatch('POST','/generate',headers={'X-Admin-Token':'audit-local-token'},deps=system)['statusCode'] == 200
    stats = system[1].list_stats()
    assert len(stats) == 1 and stats[0]['route'] == '/widgets'
    assert stats[0]['calls'] == 0
    assert 'Other API' in system[2].get('generated/latest.html').decode()


def test_bad_yaml_is_rejected(system):
    result=dispatch('POST','/spec',{'yaml':'openapi: [invalid'},
                    headers={'X-Admin-Token':'audit-local-token'},deps=system)
    assert result['statusCode'] == 400


def test_v01_base64_event_passes_real_post(monkeypatch,system):
    import api_autodoc.service as service
    monkeypatch.setattr(service, 'dependencies', lambda: system)
    data=base64.b64encode(json.dumps({'name':'Pencil','price':10}).encode()).decode()
    event={'httpMethod':'POST','url':'/products','path':'/products',
           'headers':{},'body':data,'isBase64Encoded':True,'pathParams':{}}
    answer=cloud_handler(event,None)
    assert answer['statusCode'] == 201
    assert len(system[1].list_logs()) == 1


def test_ai_client_request_without_network(monkeypatch):
    import sys, types
    recorder={}
    class FakeClient:
        def __init__(self, **kw):
            recorder.update(kw)
            self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def create(self, **kw):
            recorder['payload']=kw
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=__import__("json").dumps({"api_overview":"", "description":'Описание метода.', **{k: [] for k in ("parameters", "request_fields", "responses", "response_fields", "example_explanations", "observations")}}, ensure_ascii=False)))])
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=FakeClient))
    doc=parse_spec((ROOT/'api'/'products.yaml').read_bytes())
    description,source=AIDescriber('dummy-key','dummy-folder','yandexgpt-5.1').describe(doc['endpoints'][0])
    assert description == 'Описание метода.' and source=='yandexgpt'
    assert recorder['project'] == 'dummy-folder'
    assert recorder['payload']['model']=='gpt://dummy-folder/yandexgpt-5.1'


def test_s3_object_storage_adapter_without_network(monkeypatch):
    import sys
    data={}
    class FakeS3:
        def put_object(self, **kw):
            data[(kw['Bucket'],kw['Key'])]=(kw['Body'],kw['ContentType'])
        def get_object(self, **kw):
            import io
            return {'Body': io.BytesIO(data[(kw['Bucket'],kw['Key'])][0])}
    monkeypatch.setitem(sys.modules, 'boto3', SimpleNamespace(client=lambda *a, **kw: FakeS3()))
    artifacts=S3Artifacts('demo','https://storage.yandexcloud.net')
    artifacts.put('x/test.txt','hello','text/plain')
    assert artifacts.get('x/test.txt') == b'hello'
    assert data[('demo','x/test.txt')][1]=='text/plain'


def test_reject_cloud_with_insecure_admin_token():
    cfg=Config(yandex_id_enabled=False,access_code_enabled=True,db_backend='ydb',storage_backend='s3',ydb_endpoint='grpcs://test',
               ydb_database='/local',s3_bucket='bucket',admin_token='change-this-before-cloud')
    with pytest.raises(ValueError,match='ADMIN_TOKEN'):
        cfg.validate()

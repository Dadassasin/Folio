# Автоматизированные проверки базовых функций и журналов.
import json
import html
from pathlib import Path
import pytest
from api_autodoc.analyzer import parse_spec,calculate
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.stores import SQLiteStore
from api_autodoc.generator import build_documentation
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch, cloud_handler
from api_autodoc.config import Config,ROOT

@pytest.fixture
def env(tmp_path):
    db=SQLiteStore(tmp_path/'demo.db')
    db.seed()
    files=LocalArtifacts(tmp_path/'objects')
    files.put('openapi/products.yaml',(ROOT/'api'/'products.yaml').read_bytes())
    cfg=Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,db_backend='sqlite',storage_backend='local',sqlite_path=str(tmp_path/'demo.db'),
               artifacts_dir=str(tmp_path/'objects'),admin_token='test-secret',
               ai_api_key='',ai_folder_id='')
    return (cfg,db,files,AIDescriber())


def parse(response):
    return json.loads(response['body']) if response['body'] else {}


def test_parse_spec():
    spec=parse_spec((ROOT/'api'/'products.yaml').read_bytes())
    assert len(spec['endpoints'])==4
    assert any(x['key']=='GET /products/{id}' for x in spec['endpoints'])
    assert any(x['method']=='DELETE' for x in spec['endpoints'])


def test_products_and_real_logs(env):
    assert parse(dispatch('GET','/products',deps=env))[0]['id']=='12'
    assert parse(dispatch('GET','/products/12',deps=env))['price']==2500.0
    assert dispatch('GET','/products/no-such',deps=env)['statusCode']==404
    created=dispatch('POST','/products',{'name':'USB cable','price':100},deps=env)
    assert created['statusCode']==201
    ident=parse(created)['id']
    assert dispatch('DELETE','/products/'+ident,deps=env)['statusCode']==204
    assert len(env[1].list_logs())==5
    assert all('authorization' not in log['request_json'].lower() for log in env[1].list_logs())


def test_authentication(env):
    assert dispatch('POST','/generate',deps=env)['statusCode']==403
    assert dispatch('POST','/generate',headers={'X-Admin-Token':'bad'},deps=env)['statusCode']==403
    assert dispatch('POST','/generate',headers={'X-Admin-Token':'test-secret'},deps=env)['statusCode']==200


def test_generate_full_cycle(env):
    dispatch('GET','/products/12',deps=env)
    dispatch('GET','/products/no-such',deps=env)
    dispatch('POST','/products',{'name':'Camera','price':12990},deps=env)
    result=dispatch('POST','/generate',headers={'X-Admin-Token':'test-secret'},deps=env)
    assert result['statusCode']==200
    info=parse(result)
    assert info['requests']==3
    assert info['endpoints']==4
    assert info['ai_mode']=='off'
    out=env[2].get('generated/latest.html').decode()
    assert 'Products Demo API' in out
    assert 'YandexGPT' not in out  # Не утверждаем, что использовался ИИ, если он отключён.
    assert 'Camera' in out
    assert '&lt;' not in out or 'script' not in out
    stats=env[1].list_stats()
    assert len(stats)==4
    product_get=[x for x in stats if x['method']=='GET' and x['route']=='/products/{id}'][0]
    assert product_get['calls']==2 and product_get['errors']==1


def test_documentation_has_no_fake_stats(env):
    result=dispatch('POST','/generate',headers={'x-admin-token':'test-secret'},deps=env)
    assert parse(result)['requests']==0
    doc=env[2].get('generated/latest.html').decode()
    assert 'Реальные примеры пока отсутствуют.' in doc


def test_bad_payload_and_bool_price(env):
    assert dispatch('POST','/products',{'name':'ABC','price':True},deps=env)['statusCode']==400
    assert dispatch('POST','/products',{'name':'ABC','price':-1},deps=env)['statusCode']==400
    assert dispatch('POST','/products',{'name':'ABC','price':10},deps=env)['statusCode']==201


def test_html_autoescaped(env):
    dispatch('POST','/products',{'name':'<script>alert(1)</script>','price':3},deps=env)
    dispatch('POST','/generate',headers={'X-Admin-Token':'test-secret'},deps=env)
    out=env[2].get('generated/latest.html').decode()
    assert '<script>alert(1)</script>' not in out
    assert '&lt;script&gt;' in out or '\\u003cscript\\u003e' in out


def test_bad_openapi(tmp_path):
    with pytest.raises(ValueError):
        parse_spec(b'paths: {}')
    with pytest.raises(ValueError):
        parse_spec(b'openapi: 3.0.3\npaths: []')


def test_event_v01(monkeypatch,env):
    import api_autodoc.service as service
    monkeypatch.setattr(service,'dependencies',lambda:env)
    event={'httpMethod':'GET','url':'/products/12','path':'/products/{id}',
           'pathParams':{'id':'12'},'headers':{},'body':None}
    assert parse(cloud_handler(event,None))['name']=='Keyboard'


def test_cloud_event_bad_json(monkeypatch,env):
    import api_autodoc.service as service
    monkeypatch.setattr(service,'dependencies',lambda:env)
    event={'httpMethod':'POST','url':'/products','headers':{},'body':'not json'}
    assert cloud_handler(event,None)['statusCode']==400


def test_sanitizing_request(env):
    dispatch('POST','/products',{'name':'Screen','price':12,'token':'secret-123'},deps=env)
    assert 'secret-123' not in env[1].list_logs()[0]['request_json']

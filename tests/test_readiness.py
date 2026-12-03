# Автоматизированные проверки готовности конфигурации и безопасных примеров.
"""Регрессионные проверки готовности к развёртыванию без обращений в облако."""
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from api_autodoc.ai import AIDescriber
from api_autodoc.analyzer import parse_spec, calculate
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.config import Config, ROOT
from api_autodoc.generator import build_documentation
from api_autodoc.service import dispatch
from api_autodoc.stores import SQLiteStore


@pytest.fixture
def system(tmp_path):
    db = SQLiteStore(tmp_path / 'test.db')
    db.seed()
    files = LocalArtifacts(tmp_path / 'objects')
    files.put('openapi/products.yaml', (ROOT / 'api/products.yaml').read_bytes())
    return Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,admin_token='test-secret'), db, files, AIDescriber()


def generate(system):
    return dispatch('POST', '/generate', headers={'X-Admin-Token': 'test-secret'}, deps=system)


def test_ai_receives_bounded_safe_real_examples(monkeypatch, system):
    dispatch('POST', '/products', {'name': 'Camera', 'price': 100, 'token': 'DO-NOT-SEND'}, deps=system)
    spec = parse_spec(system[2].get('openapi/products.yaml'))
    post = next(e for e in calculate(spec, system[1].list_logs())['endpoints'] if e['method'] == 'POST')
    captured = {}
    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=__import__("json").dumps({"api_overview":"", "description":'Создаёт товар.', **{k: [] for k in ("parameters", "request_fields", "responses", "response_fields", "example_explanations", "observations")}}, ensure_ascii=False)))])
    monkeypatch.setitem(sys.modules, 'openai', SimpleNamespace(OpenAI=lambda **kw: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))))
    AIDescriber('fake', 'folder').describe(post)
    payload = json.loads(captured['messages'][1]['content'])
    assert payload['examples'][0]['request'] == {'name': 'Camera', 'price': 100}
    assert payload['examples'][0]['status'] == 201
    assert 'DO-NOT-SEND' not in str(payload)


def test_markdown_contains_real_request_and_response(system):
    dispatch('POST', '/products', {'name': 'Camera', 'price': 100}, deps=system)
    assert generate(system)['statusCode'] == 200
    md = system[2].get('generated/latest.md').decode()
    assert 'Пример запроса (POST /products)' in md
    assert 'Пример ответа HTTP 201' in md
    assert '"name": "Camera"' in md


def test_ai_outage_keeps_documentation_and_reports_fallback(system, caplog):
    class BrokenAI:
        enabled = True
        def describe(self, endpoint):
            raise RuntimeError('SECRET-ERROR')
    result = build_documentation(system[1], system[2], BrokenAI())
    assert result['ai_mode'] == 'fallback' and result['ai_failures'] == 4
    assert 'SECRET-ERROR' not in caplog.text
    page = system[2].get('generated/latest.html').decode()
    assert 'Источник описаний: OpenAPI.' in page and 'Ошибок получения описания от модели: 4' in page


def test_spec_author_is_saved_and_invalid_author_does_not_replace_spec(system):
    raw = system[2].get('openapi/products.yaml')
    result = dispatch('POST', '/spec', {'yaml': raw.decode(), 'author': 'Студент'},
                      headers={'X-Admin-Token': 'test-secret'}, deps=system)
    assert result['statusCode'] == 200
    rows = system[1]._read('SELECT author FROM api_specs')
    assert rows[0]['author'] == 'Студент'
    result = dispatch('POST', '/spec', {'yaml': raw.decode(), 'author': ''},
                      headers={'X-Admin-Token': 'test-secret'}, deps=system)
    assert result['statusCode'] == 400
    assert system[2].get('openapi/products.yaml') == raw


def test_server_error_is_logged_without_exception_contents(monkeypatch, system, caplog):
    def fail():
        raise RuntimeError('SECRET-DATABASE')
    monkeypatch.setattr(system[1], 'list_products', fail)
    result = dispatch('GET', '/products', deps=system)
    assert result['statusCode'] == 500
    log = system[1].list_logs()[0]
    assert log['status_code'] == 500
    assert 'SECRET-DATABASE' not in result['body'] + log['response_json'] + caplog.text


def test_stats_replace_rolls_back_on_insert_failure(system):
    generate(system)
    before = system[1].list_stats()
    with pytest.raises(sqlite3.IntegrityError):
        system[1].add_stats([{'key': None, 'method': None, 'path': '/broken', 'count': 1,
                             'errors': 0, 'avg_ms': 1, 'has_example': True}], 'now')
    assert system[1].list_stats() == before


@pytest.mark.parametrize('raw', [
    b'openapi: 3.0.3\ninfo: bad\npaths: {}',
    b'openapi: 3.0.3\npaths: { /x: {get: {responses: []}}}',
    b'openapi: 3.0.3\npaths: {}\nx: &x [*x]',
    b'openapi: 3.0.3\npaths: { /x: {get: {parameters: wrong}}}',
])
def test_malformed_spec_is_rejected_without_changing_active_version(raw, system):
    before = system[2].get('openapi/products.yaml')
    result = dispatch('POST', '/spec', {'yaml': raw.decode()},
                      headers={'X-Admin-Token': 'test-secret'}, deps=system)
    assert result['statusCode'] == 400
    assert system[2].get('openapi/products.yaml') == before


def test_log_limit_selects_latest_3000(system):
    db = system[1]
    with db._connect() as con:
        con.executemany('INSERT INTO request_logs VALUES (?,?,?,?,?,?,?,?)',
                        [(str(i), f'2026-11-24T00:00:{i:05d}', 'GET', '/products', 200, 2, '{}', '{}')
                         for i in range(3001)])
    logs = db.list_logs()
    assert len(logs) == 3000 and logs[0]['request_id'] == '3000'
    doc = calculate(parse_spec(system[2].get('openapi/products.yaml')), logs)
    assert doc['total_requests'] == 3000 and doc['possibly_truncated']


def test_operation_parameter_overrides_shared_parameter():
    raw = json.dumps({'openapi': '3.0.3', 'paths': {'/x': {
        'parameters': [{'name': 'q', 'in': 'query', 'schema': {'type': 'string'}}],
        'get': {'parameters': [{'name': 'q', 'in': 'query', 'schema': {'type': 'integer'}}],
                'responses': {'200': {'description': 'OK'}}}}}})
    params = parse_spec(raw)['endpoints'][0]['parameters']
    assert len(params) == 1 and params[0]['type'] == 'integer'


def test_ydb_stats_are_replaced_in_one_transaction():
    from api_autodoc.stores import YDBStore
    from contextlib import nullcontext
    calls=[]
    class Transaction:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=None):
            calls.append((sql,params))
            return nullcontext()
        def commit(self): calls.append(('COMMIT',None))
    class Session:
        def transaction(self): return Transaction()
    store=YDBStore('endpoint','database')
    store.retry_operation=lambda operation,**kw:operation(Session())
    store.add_stats([{'key':'GET /x','method':'GET','path':'/x','count':2,'errors':0,'avg_ms':3,'has_example':True}], 'now')
    assert len(calls)==3
    assert calls[0][0]=='DELETE FROM endpoint_stats;'
    assert calls[1][1]['$calls']==2 and calls[-1][0]=='COMMIT'


def test_package_is_reproducible_and_excludes_secrets(tmp_path):
    import importlib.util
    from zipfile import ZipFile
    spec=importlib.util.spec_from_file_location('build_zip', ROOT/'scripts/build_function_zip.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    first=module.build(tmp_path/'first.zip')
    second=module.build(tmp_path/'second.zip')
    assert first.read_bytes()==second.read_bytes()
    with ZipFile(first) as archive:
        names=archive.namelist()
        assert {'requirements.txt','requirements-cloud.lock','index.py','templates/documentation.html'}.issubset(names)
        assert not any('.env' in name or '__pycache__' in name for name in names)
        for name in names:
            assert archive.read(name)==(ROOT/name).read_bytes()


def test_real_http_smoke_and_bad_json_are_logged(monkeypatch, system):
    import importlib.util
    import threading
    import urllib.request
    import urllib.error
    from http.server import ThreadingHTTPServer
    from api_autodoc.local_server import Handler
    import api_autodoc.local_server as server_module
    monkeypatch.setattr(server_module,'dispatch',lambda *args,**kw: dispatch(*args,**kw,deps=system))
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        req=urllib.request.Request(base+'/products',data=b'not-json',method='POST')
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        assert error.value.code==400
        assert system[1].list_logs()[0]['status_code']==400
        spec=importlib.util.spec_from_file_location('smoke_http', ROOT/'scripts/smoke_http.py')
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result=module.smoke(base,'test-secret')
        assert result['ai_mode']=='off'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_successful_example_is_first_and_cyrillic_stays_readable(system):
    dispatch('POST','/products',{'name':'Камера','price':3},deps=system)
    dispatch('POST','/products',{'name':'','price':-1},deps=system)
    generate(system)
    html=system[2].get('generated/latest.html').decode()
    assert html.index('Фактический HTTP 201') < html.index('Фактический HTTP 400')
    assert 'Требуются name' in html
    assert '\\u0422' not in html


def test_mixed_ai_result_does_not_claim_every_description_is_ai(system):
    class PartialAI:
        enabled=True
        def describe(self, endpoint):
            if endpoint['method']=='POST':
                raise TimeoutError()
            return 'Описание метода.', 'yandexgpt'
    result=build_documentation(system[1],system[2],PartialAI())
    assert result['ai_mode']=='mixed' and result['ai_failures']==1
    html=system[2].get('generated/latest.html').decode()
    assert 'Источник описаний: OpenAPI и YandexGPT.' in html and 'Методов с исходным описанием OpenAPI: 1.' in html

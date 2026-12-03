# Автоматизированные проверки отказоустойчивости генерации.
"""Регрессионные проверки надёжности без внешнего ИИ и облачных обращений."""
import json
import sys
from types import SimpleNamespace
import pytest
from api_autodoc.ai import AIDescriber
from api_autodoc.ai_structure import clean_text, decode_output, parse_compact_output, OutputError
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.config import Config
from api_autodoc.generation_jobs import start_job, get_job, process_chunk, control
from api_autodoc.generation_core import set_state
from api_autodoc.platform import create_project, repo
from api_autodoc.service import dispatch
from api_autodoc.stores import SQLiteStore,YDBStore
from test_ai_retry_hotfix import completion
from test_ai_structure import install_fake,response
from test_generation_jobs import drain,unlock

@pytest.mark.parametrize('text', ['1 <= orderId <= 10','0 < price < 1000','List<User>', 'Map<String, Object>', 'result => result.id','≤ ≥ ≠ ± ∞','https://example.com?a=1&b=2','/store/order/{orderId}', '#/components/schemas/User',r'(?<=abc)\d{10}', 'Authorization: Bearer <token>', 'user@example.com','password: ${PASSWORD}', 'UTF-8: кириллица, 日本語, 😀','application/json; charset=utf-8','string | null'])
def test_technical_prose(text):
    assert clean_text(text)==text

@pytest.mark.parametrize('text', ['<script>alert(1)</script>', '<img src=x onerror=alert(1)>','<svg onload=alert(1)>','user@private.example','password: real-secret-value','bad\ud800'])
def test_unsafe_prose(text):
    assert not clean_text(text)

def test_compact_json_variants():
    for raw in ('\ufeff{"description":"id > 0"}', '```json\n{"description":"id > 0"}\n```',json.dumps('{"description":"id > 0"}'),'{"description":"id > 0","unknown":true}'):
        assert parse_compact_output(decode_output(raw))=='id > 0'
    with pytest.raises(OutputError):parse_compact_output(decode_output('{"description":"one","description":"two"}'))

def test_legacy_job_resumes_and_falls_back(tmp_path,monkeypatch):
    calls=[]
    def complete(**kw):
        payload=json.loads(kw['messages'][1]['content']);path=payload['path'];fmt=kw.get('response_format');mode='plain' if fmt is None else 'compact' if fmt['json_schema']['schema']['required']==['description'] else 'full';calls.append((path,mode))
        if path=='/items/10':return completion('broken json' if mode!='plain' else '<script>bad</script>')
        return completion(json.dumps(response(payload)))
    install_fake(monkeypatch,complete)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='test-secret',allow_offline_generation=False,generation_chunk_methods=1),SQLiteStore(tmp_path/'job.db'),LocalArtifacts(tmp_path/'files'),AIDescriber('fake','folder'))
    spec={'openapi':'3.0.3','info':{'title':'Reliability','version':'1.0'},'paths':{f'/items/{i:02}':{'get':{'summary':f'Operation {i}','responses':{'200':{'description':'OK'}}}} for i in range(19)}}
    aid=create_project(deps,{'spec':spec})['api_id'];jid=start_job(deps,aid,schedule=False)['job_id']
    for _ in range(10):
        job=get_job(deps,aid,jid);process_chunk(deps,aid,jid,job['_ticket'])
    before=get_job(deps,aid,jid);assert before['processed']==10
    def pause(tx):
        j=tx.get('runs',aid,jid);j['failure_reason']='ai_schema';set_state(tx,j,'paused_error','Old job');tx.put('runs',aid,j,jid)
    repo(deps[1]).transaction(pause)
    control(deps,aid,jid,'resume');done=drain(deps,aid,jid)
    assert done['status']=='done' and done['processed']==19 and done['ai_completed']==18 and done['fallback_count']==1
    assert done['result_keys'][:10]==before['result_keys'] and len(calls)==20
    assert [mode for path,mode in calls if path=='/items/10']==['compact','plain']
    assert done['tokens_charged']==5000
    html=deps[2].get(done['html_key']).decode();md=deps[2].get(done['markdown_key']).decode()
    assert 'Описание из OpenAPI' in html and 'OpenAPI' in md and '<script>bad</script>' not in html


def test_ydb_outage_shell_health_circuit_and_recovery(tmp_path,monkeypatch):
    clock=[100.];available=[False];calls=[]
    class Unavailable(Exception):pass
    class Driver:
        def __init__(self,**kw):calls.append('driver')
        def wait(self,**kw):
            calls.append('wait')
            if not available[0]:raise Unavailable('private details')
    class Pool:
        def __init__(self,d):pass
        def execute_with_retries(self,sql,*a,**kw):calls.append(sql);return []
    monkeypatch.setitem(sys.modules,'ydb',SimpleNamespace(Driver=Driver,QuerySessionPool=Pool,credentials_from_env_variables=lambda:None,RetrySettings=lambda **kw:kw))
    store=YDBStore('endpoint','database');store.circuit.clock=lambda:clock[0]
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='test-secret'),store,LocalArtifacts(tmp_path/'files'),AIDescriber())
    assert dispatch('GET','/health',deps=deps)['statusCode']==200
    assert dispatch('GET','/login',deps=deps)['statusCode']==200
    assert dispatch('GET','/help',deps=deps)['statusCode']==200
    assert calls==[]
    r=dispatch('GET','/ready',headers={'Accept':'text/html'},deps=deps);assert r['statusCode']==503 and json.loads(r['body'])['code']=='database_unavailable'
    assert r['headers']['Retry-After']=='10' and 'private details' not in r['body']
    assert dispatch('GET','/api/status',deps=deps)['statusCode']==503 and calls.count('wait')==1
    assert dispatch('GET','/',deps=deps)['statusCode']==200
    assert dispatch('GET','/missing-path',headers={'Accept':'text/html'},deps=deps)['statusCode']==404
    assert dispatch('GET','/missing-path',headers={'Accept':'application/json'},deps=deps)['statusCode']==404
    available[0]=True;clock[0]+=9
    assert dispatch('GET','/ready',deps=deps)['statusCode']==200 and calls.count('wait')==2
    assert 'SELECT 1;' in calls

def test_outage_never_grants_session_or_public_access(tmp_path,monkeypatch):
    cfg=Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='test-secret')
    artifacts=LocalArtifacts(tmp_path/'files');local=(cfg,SQLiteStore(tmp_path/'local.db'),artifacts,AIDescriber())
    login=dispatch('POST','/api/session',{'token':'test-secret'},deps=local);assert login['statusCode']==200
    cookie=login['headers']['Set-Cookie'].split(';')[0]
    from api_autodoc.resilience import DatabaseUnavailable
    store=YDBStore('endpoint','database');store.retry_operation=lambda *a,**kw: (_ for _ in ()).throw(DatabaseUnavailable('unavailable'))
    deps=(cfg,store,artifacts,AIDescriber())
    headers={'Cookie':cookie,'Accept':'text/html'}
    shell=dispatch('GET','/',headers=headers,deps=deps)
    assert shell['statusCode']==200 and 'test-secret' not in shell['body']
    assert dispatch('GET','/api/session',headers=headers,deps=deps)['statusCode']==503
    assert dispatch('GET','/api/projects',headers=headers,deps=deps)['statusCode']==503
    assert dispatch('GET','/share/'+'a'*64,headers=headers,deps=deps)['statusCode'] in (404,503)

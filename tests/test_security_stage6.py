# Автоматизированные проверки безопасности и защиты секретов.
import io
import json
from dataclasses import replace
from types import SimpleNamespace
from zipfile import ZipFile
import pytest
from api_autodoc.secret_guard import credentials, contains, redact
from api_autodoc.platform import create_project, ingest, repo
from api_autodoc.service import dispatch
from api_autodoc.ai import AIDescriber, AIResponseError
from api_autodoc.generation_jobs import start_job, get_job
from api_autodoc.security_limits import reserve_ai
from test_platform import system, spec, log, call, data
from test_generation_jobs import setup, drain
from test_ai_structure import endpoint, response, install_fake

# Не настоящие учётные данные, а стабильная контрольная строка без формата токена провайдера.
CANARY='FOLIO_TEST_CANARY_39d1a794e2a5'


def protected_system(system):
    return (replace(system[0],ai_api_key=CANARY,ai_folder_id='folder',yandex_id_client_secret=CANARY+'oauth',session_secret=CANARY+'session'),*system[1:])


def test_configuration_repr_hides_credentials(system):
    deps=protected_system(system)
    assert CANARY not in repr(deps[0])
    assert deps[0].admin_token not in repr(deps[0])


def test_upload_known_secret_rejected(system):
    deps=protected_system(system)
    for kind in ('spec','yaml'):
        s=spec();s['info']['description']=CANARY
        r=call(deps,'POST','/api/projects',{kind:s if kind=='spec' else json.dumps(s)})
        assert r['statusCode']==400 and CANARY not in r['body']
    assert repo(deps[1]).list('apis')==[]


def test_secret_in_proxy_log_masked_and_path_rejected(system):
    deps=protected_system(system)
    p=create_project(deps,{'spec':spec(),'capture_bodies':True,'body_fields':['name']})
    result=ingest(deps,p['api_id'],[log(response_body={'name':CANARY}),log('two',path='/users/'+CANARY)],source='proxy')
    assert (result['imported'],result['invalid'])==(1,1)
    rows=repo(deps[1]).list('logs',p['api_id'])
    assert json.loads(rows[0]['response_json'])['name']=='[REDACTED]'
    assert CANARY not in json.dumps(rows)


def test_legacy_document_with_secret_blocked(system):
    deps=protected_system(system)
    p=create_project(deps,{'spec':spec()})
    record=repo(deps[1]).get('specs',p['api_id'],p['active_spec_id'])
    deps[2].put(record['object_key'],CANARY)
    r=call(deps,'GET',f'/projects/{p["api_id"]}/openapi')
    assert r['statusCode'] in (400,409) and CANARY not in r['body']


def test_ai_payload_and_provider_response(system,monkeypatch):
    ep=endpoint();ep['summary']='Accidental '+CANARY
    def complete(**kwargs):
        assert CANARY not in json.dumps(kwargs['messages'])
        payload=json.loads(kwargs['messages'][1]['content']);out=response(payload)
        out['description']=CANARY
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(content=json.dumps(out)))])
    install_fake(monkeypatch,complete)
    with pytest.raises(AIResponseError):AIDescriber(CANARY,'folder').describe_metered(ep)


def test_proxy_does_not_forward_configured_secret(system,monkeypatch):
    deps=protected_system(system)
    p=create_project(deps,{'spec':spec(),'base_url':'https://example.com'})
    data(call(deps,'PATCH',f'/api/projects/{p["api_id"]}',{'proxy_enabled':True}))
    monkeypatch.setattr('api_autodoc.proxy.resolve_target',lambda *a:'93.184.216.34')
    monkeypatch.setattr('api_autodoc.proxy.exchange',lambda *a:pytest.fail('secret forwarded'))
    r=dispatch('GET',f'/proxy/{p["api_id"]}/users/me',headers={'x-folio-proxy-key':p['ingest_key'],'authorization':'Bearer '+CANARY},deps=deps)
    assert r['statusCode']==400 and CANARY not in r['body']


def test_project_and_log_limits(system):
    deps=(replace(system[0],max_projects_per_account=1,max_logs_per_project=1),*system[1:])
    p=create_project(deps,{'spec':spec()})
    assert call(deps,'POST','/api/projects',{'spec':spec()})['statusCode']==429
    assert ingest(deps,p['api_id'],[log()])['imported']==1
    assert ingest(deps,p['api_id'],[log()])['skipped']==1
    r=call(deps,'POST',f'/api/projects/{p["api_id"]}/logs',log('two'))
    assert r['statusCode']==429
    assert repo(deps[1]).get('apis',p['api_id'])['log_count']==1


def test_daily_limits_transaction_and_account_isolation(system):
    cfg=replace(system[0],max_daily_ai_tokens=10,max_global_daily_ai_tokens=15)
    def reserve(owner,n):return repo(system[1]).transaction(lambda tx:reserve_ai(tx,cfg,owner,n))
    assert reserve('one',8) and not reserve('one',3)
    assert reserve('two',7) and not reserve('two',1)
    assert not reserve('three',1)


def test_generation_quota_stops_before_provider(setup):
    deps,ai,project=setup;aid=project(1)
    deps=(replace(deps[0],max_daily_ai_tokens=1),*deps[1:])
    job=start_job(deps,aid,schedule=False);done=drain(deps,aid,job['job_id'])
    assert done['status']=='paused_error' and done['failure_reason']=='account_quota' and not ai.calls


def test_release_scanner_reports_no_secret_values():
    from scripts.check_release_secrets import scan
    mem=io.BytesIO()
    with ZipFile(mem,'w') as z:z.writestr('.env','x');z.writestr('file.txt',CANARY)
    with ZipFile(mem) as z:found=scan(z,(CANARY,))
    assert len(found)==2 and CANARY not in repr(found)


def test_browser_responses_do_not_expose_server_credentials(system):
    deps=protected_system(system)
    for path in ('/login','/help','/api/session','/api/projects','/health'):
        r=dispatch('GET',path,deps=deps)
        assert CANARY not in json.dumps(r) and deps[0].admin_token not in json.dumps(r)
    logged=dispatch('POST','/api/session',{'token':deps[0].admin_token},deps=deps)
    assert logged['statusCode']==200
    assert CANARY not in json.dumps(logged) and deps[0].admin_token not in json.dumps(logged)
    p=create_project(deps,{'spec':spec()})
    r=call(deps,'GET',f'/api/projects/{p["api_id"]}')
    assert r['statusCode']==200 and CANARY not in json.dumps(r) and p['ingest_key'] not in json.dumps(r)


def test_generation_does_not_checkpoint_leaked_secret(setup):
    deps,ai,project=setup;aid=project(1)
    deps=(replace(deps[0],ai_api_key=CANARY,ai_folder_id='folder'),*deps[1:])
    ai.describe_metered=lambda ep: {'description':CANARY,'source':'yandexgpt','input_tokens':10,'output_tokens':10}
    job=start_job(deps,aid,schedule=False);done=drain(deps,aid,job['job_id'])
    assert done['status']=='paused_error' and done['processed']==0
    assert CANARY not in json.dumps(done)
    assert all(CANARY.encode() not in p.read_bytes() for p in deps[2].root.rglob('*') if p.is_file())


def test_http_console_never_logs_path_or_query(monkeypatch):
    from api_autodoc.local_server import Handler
    handler=Handler.__new__(Handler);handler.command='GET';handler.path='/api/'+CANARY+'?key='+CANARY
    lines=[]
    handler.log_message=lambda fmt,*args:lines.append(fmt%args)
    handler.log_request(200,100)
    handler.log_error('Bad request: %s',CANARY)
    assert CANARY not in '\n'.join(lines) and '200' in lines[0]


def test_old_archive_spec_with_secret_cannot_be_downloaded(system):
    deps=protected_system(system);p=create_project(deps,{'spec':spec()})
    metadata=repo(deps[1]).get('specs',p['api_id'],p['active_spec_id'])
    old=spec();old['info']['description']=CANARY
    deps[2].put(metadata['object_key'],json.dumps(old))
    r=call(deps,'GET',f'/projects/{p["api_id"]}/specs/{metadata["spec_id"]}/openapi')
    assert r['statusCode']==409 and CANARY not in r['body']


def test_proxy_rate_limit_before_upstream(system,monkeypatch):
    deps=(replace(system[0],proxy_requests_per_minute=1),*system[1:])
    p=create_project(deps,{'spec':spec(),'base_url':'https://example.com'})
    data(call(deps,'PATCH',f'/api/projects/{p["api_id"]}',{'proxy_enabled':True}))
    monkeypatch.setattr('api_autodoc.proxy.resolve_target',lambda *a:'93.184.216.34')
    calls=[]
    def upstream(*a):
        calls.append(a);return 200,{'content-type':'application/json'},b'{}'
    monkeypatch.setattr('api_autodoc.proxy.exchange',upstream)
    def request():return dispatch('GET',f'/proxy/{p["api_id"]}/users/me',headers={'x-folio-proxy-key':p['ingest_key']},deps=deps)
    assert request()['statusCode']==200
    assert request()['statusCode']==429 and len(calls)==1

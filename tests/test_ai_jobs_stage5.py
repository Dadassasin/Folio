# Автоматизированные проверки фоновых заданий, повторов и восстановления.
"""Этап 5: повторные попытки, восстановление сохранённых заданий и цели пояснений."""
import json
from dataclasses import replace
import httpx
import pytest
from api_autodoc.generation_jobs import (start_job, get_job, process_chunk, claim, begin_attempt,
    cache_key, record_response, control, public_job, pre_send_failure)
from api_autodoc.job_dispatch import recover_pending
from api_autodoc.platform import repo
from api_autodoc.ai_structure import SECTIONS, parse_output, resolved_enrichment
from api_autodoc.ai import description_input
from api_autodoc.generator import render_html, render_markdown
from api_autodoc.analyzer import calculate,parse_spec
from test_generation_jobs import setup, drain


def expired(deps,api,job):
    def change(tx):
        row=tx.get('runs',api,job);row['_lease_until']=0;tx.put('runs',api,row,job)
    repo(deps[1]).transaction(change)


def test_connect_timeout_retries_once_without_extra_token_charge(setup):
    deps,ai,project=setup;aid=project(1);original=ai.describe_metered;calls=[]
    def fail_once(ep):
        calls.append(ep['key'])
        if len(calls)==1:
            try:raise httpx.ConnectTimeout('TLS SECRET')
            except httpx.ConnectTimeout as exc:raise TimeoutError('SDK') from exc
        return original(ep)
    ai.describe_metered=fail_once
    job=start_job(deps,aid,schedule=False);done=drain(deps,aid,job['job_id'])
    assert done['status']=='done' and done['attempts']==2 and done['safe_retries']==1
    assert done['tokens_charged']==120 and done['uncertain_tokens']==0 and len(calls)==2
    assert 'SECRET' not in json.dumps(public_job(done))


def test_connect_retry_is_bounded(setup):
    deps,ai,project=setup;aid=project(1);calls=[]
    def fail(ep):
        calls.append(ep['key']);raise httpx.ConnectError('DNS error')
    ai.describe_metered=fail
    job=start_job(deps,aid,schedule=False);paused=drain(deps,aid,job['job_id'])
    assert paused['status']=='paused_error' and paused['failure_reason']=='ai_connect'
    assert len(calls)==2 and paused['tokens_charged']==0 and not public_job(paused)['uncertain_request']


@pytest.mark.parametrize('error',[httpx.ReadTimeout('read'),httpx.WriteTimeout('write'),TimeoutError('generic')])
def test_ambiguous_failures_never_retried(setup,error):
    deps,ai,project=setup;aid=project(1);calls=[]
    def fail(ep):calls.append(ep['key']);raise error
    ai.describe_metered=fail
    job=start_job(deps,aid,schedule=False);paused=drain(deps,aid,job['job_id'])
    assert len(calls)==1 and paused['status']=='paused_error' and public_job(paused)['uncertain_request']
    assert not pre_send_failure(error)


def test_minimum_chunk_makes_progress(setup):
    deps,ai,project=setup;deps=(replace(deps[0],generation_chunk_seconds=25),*deps[1:]);aid=project(2)
    job=start_job(deps,aid,schedule=False);assert drain(deps,aid,job['job_id'])['status']=='done'
    assert len(ai.calls)==2


def test_recovery_of_checkpoint_without_provider_replay(setup,monkeypatch):
    deps,ai,project=setup;aid=project(1);job=start_job(deps,aid,schedule=False);jid=job['job_id'];row=get_job(deps,aid,jid)
    owner=claim(deps,aid,jid,row['_ticket']);ep=json.loads(deps[2].get(row['_snapshot_key']))['doc']['endpoints'][0]
    assert begin_attempt(deps,row,owner,ep,cache_key(row,ep));value=ai.describe_metered(ep)
    assert record_response(deps,row,owner,value)
    expired(deps,aid,jid);monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *args:None)
    assert recover_pending(deps)['queued']==1
    # Билет и идентификатор владельца старого обработчика больше недействительны.
    assert claim(deps,aid,jid,row['_ticket']) is None
    done=drain(deps,aid,jid);assert done['status']=='done' and len(ai.calls)==1


def test_recovery_never_replays_unknown_provider_call(setup,monkeypatch):
    deps,ai,project=setup;aid=project(1);job=start_job(deps,aid,schedule=False);jid=job['job_id'];row=get_job(deps,aid,jid)
    owner=claim(deps,aid,jid,row['_ticket']);ep=json.loads(deps[2].get(row['_snapshot_key']))['doc']['endpoints'][0]
    assert begin_attempt(deps,row,owner,ep,cache_key(row,ep));expired(deps,aid,jid)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *args:pytest.fail('must not dispatch'))
    assert recover_pending(deps)['paused']==1
    paused=get_job(deps,aid,jid);assert public_job(paused)['uncertain_request'] and paused['uncertain_tokens']>0 and not ai.calls
    assert recover_pending(deps)['paused']==0


def test_publication_resume_without_model_replay(setup,monkeypatch):
    deps,ai,project=setup;aid=project(2);job=start_job(deps,aid,schedule=False);jid=job['job_id'];original=deps[2].put
    def fail(key,*args,**kw):
        if key.endswith('documentation.md'):raise OSError('secret')
        return original(key,*args,**kw)
    monkeypatch.setattr(deps[2],'put',fail);paused=drain(deps,aid,jid)
    assert paused['status']=='paused_error' and paused['processed']==2
    monkeypatch.setattr(deps[2],'put',original);monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *args:None)
    control(deps,aid,jid,'resume');done=drain(deps,aid,jid)
    assert done['status']=='done' and len(ai.calls)==2 and deps[2].get(done['markdown_key'])


def test_nested_and_response_field_targets_render_in_both_formats():
    schema={'type':'object','properties':{'items':{'type':'array','items':{'type':'object','properties':{'id':{'type':'integer'}}}}}}
    spec={'openapi':'3.0.3','info':{'title':'Nested','version':'1'},'paths':{'/nested':{'post':{'requestBody':{'content':{'application/json':{'schema':schema}}},'responses':{'200':{'description':'OK','content':{'application/json':{'schema':schema}}}}}}}}
    doc=calculate(parse_spec(json.dumps(spec)),[]);ep=doc['endpoints'][0];payload=description_input(ep)
    request=next(x for x in payload['editorial_targets']['request_fields'] if x['path']=='/items/*/id')
    response=next(x for x in payload['editorial_targets']['response_fields'] if x['path']=='/items/*/id')
    obj={'description':'Обрабатывает элементы.', 'api_overview':'',**{k:[] for k in SECTIONS}}
    obj['request_fields']=[{'ref':request['ref'],'description':'Пояснение вложенного запроса'}]
    obj['response_fields']=[{'ref':response['ref'],'description':'Пояснение вложенного ответа'},{'ref':'invented','description':'Несуществующее поле'}]
    desc,structured,_=parse_output(json.dumps(obj),payload);ep.update(description=desc,description_source='yandexgpt',ai_enrichment=resolved_enrichment(payload,structured))
    for rendered in (render_html(doc,'YandexGPT'),render_markdown(doc)):
        assert 'Пояснение вложенного запроса' in rendered and 'Пояснение вложенного ответа' in rendered
        assert 'Несуществующее поле' not in rendered

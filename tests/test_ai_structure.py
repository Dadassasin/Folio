# Автоматизированные проверки структурированных ответов модели и фильтрации.
import json
import sys
from types import SimpleNamespace
from dataclasses import replace
import pytest
from api_autodoc.ai import AIDescriber, AIResponseError, description_input, reservation
from api_autodoc.ai_structure import SECTIONS, MAX_OUTPUT, observed_facts, parse_output
from api_autodoc.analyzer import calculate,parse_spec
from api_autodoc.config import Config,ROOT
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.stores import SQLiteStore
from api_autodoc.platform import create_project,repo
from api_autodoc.generation_jobs import start_job,get_job,process_chunk,control
from api_autodoc.service import dispatch


def endpoint():
    doc=calculate(parse_spec((ROOT/'api/tasks.yaml').read_bytes()),[])
    ep=next(e for e in doc['endpoints'] if e['method']=='PATCH')
    ep.update(count=1, status_counts={'404':1}, examples=[{'status':404,'request':{'title':'sample'},'response':{'error':'not found'}}])
    return ep


def response(payload):
    out={'api_overview':'API для управления задачами.' if payload.get('api_context') else '', 'description':'Изменяет задачу по идентификатору.', **{k:[] for k in SECTIONS}}
    for section, targets in payload['editorial_targets'].items():
        out[section]=[{'ref':t['ref'],'description':f'Пояснение {section} {t["ref"]}'} for t in targets]
    return out


def install_fake(monkeypatch, callback):
    monkeypatch.setitem(sys.modules,'openai',SimpleNamespace(OpenAI=lambda **kw:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=callback)))))


def test_request_and_filter_references(monkeypatch):
    ep=endpoint(); captured={}
    def complete(**kwargs):
        captured.update(kwargs); payload=json.loads(kwargs['messages'][1]['content']); out=response(payload)
        out['parameters'] += [{'ref':'invented','description':'Несуществующий параметр'}, {'ref':'p0','description':'Дубликат'}]
        out['responses'] += [{'ref':'999','description':'Неизвестный статус'}]
        out['request_fields'][0]['description']='Название — задачи'
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(content=json.dumps(out)))],usage=SimpleNamespace(prompt_tokens=200,completion_tokens=100))
    install_fake(monkeypatch,complete)
    value=AIDescriber('fake','folder').describe_metered(ep)
    assert captured['response_format']['type']=='json_schema'
    assert 1500<=captured['max_tokens']<=reservation(ep)['output']==MAX_OUTPUT
    assert value['enrichment']['request_fields'][0]['description']=='Название: задачи'
    assert len(value['enrichment']['parameters'])==1
    assert len(value['enrichment']['responses'])==1
    assert len(value['enrichment']['observations'])==1
    assert 'invented' not in json.dumps(value)
    assert value['input_tokens']==200


@pytest.mark.parametrize('raw,finish',[('not json','stop'),('{"description":42}','stop'),('{}','length'),('{}','content_filter'),('{"description":"a","description":"b"}','stop')])
def test_invalid_provider_response_not_published(monkeypatch,raw,finish):
    install_fake(monkeypatch,lambda **kw:SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish,message=SimpleNamespace(content=raw))]))
    with pytest.raises(AIResponseError):AIDescriber('fake','folder').describe_metered(endpoint())


def test_default_and_range_statuses():
    ep=endpoint(); assert observed_facts(ep)[0]['status']=='404'
    ep['responses']=['200','4XX']; assert observed_facts(ep)==[]
    ep['responses']=['default']; assert observed_facts(ep)==[]


def test_structured_publication_and_cache(tmp_path,monkeypatch):
    calls=[]
    def complete(**kw):
        payload=json.loads(kw['messages'][1]['content']); calls.append(payload)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(content=json.dumps(response(payload))))],usage=SimpleNamespace(prompt_tokens=200,completion_tokens=100))
    install_fake(monkeypatch,complete)
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='structured-test',allow_offline_generation=False),SQLiteStore(tmp_path/'test.db'),LocalArtifacts(tmp_path/'objects'),AIDescriber('fake','folder'))
    p=create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8'),'capture_bodies':True}); aid=p['api_id']
    log={'request_id':'sample','timestamp':'2026-11-26T12:00:00Z','method':'PATCH','path':'/tasks/42','status_code':404,'duration_ms':10,'request_body':{'title':'sample'},'response_body':{'error':'not found'}}
    res=dispatch('POST',f'/api/projects/{aid}/logs',log,{'X-Ingest-Key':p['ingest_key']},deps=deps)
    assert res['statusCode'] in (200,201,202), res
    def run():
        job=start_job(deps,aid,schedule=False)
        for _ in range(20):
            private=get_job(deps,aid,job['job_id'])
            if private['status']!='queued':return private
            process_chunk(deps,aid,job['job_id'],private['_ticket'],raise_errors=True)
        raise AssertionError('not finished')
    first=run(); assert first['status']=='done' and len(calls)==5
    html=deps[2].get(first['html_key']).decode(); md=deps[2].get(first['markdown_key']).decode()
    for text in ('Пояснение parameters p0','Пояснение request_fields f0','Пояснение responses r0','Пояснение observations o0','HTTP 404 отсутствует в OpenAPI'):
        assert text in html and text.replace('_','\\_') in md
    assert 'Пояснение example_explanations e0' not in html  # Неописанный статус 404 не должен считаться допустимым примером.
    assert 'Возможности API: YandexGPT' not in html and 'Пояснение YandexGPT:' not in md
    assert 'API для управления задачами.' in html and 'API для управления задачами.' in md
    assert sum(bool(p.get('api_context')) for p in calls)==1
    before=deps[2].get(first['html_key'])
    def reset(tx):
        row=tx.get('apis',aid);row['last_generation_at']=0;tx.put('apis',aid,row)
    repo(deps[1]).transaction(reset)
    second=run(); assert second['cache_hits']==5 and len(calls)==5
    assert 'Пояснение request_fields f0' in deps[2].get(second['html_key']).decode()
    assert deps[2].get(first['html_key'])==before

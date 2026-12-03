# Автоматизированные проверки повторных попыток при некорректном ответе модели.
"""Регрессия: явные повторные попытки при постоянно некорректном ответе YandexGPT."""
import json
from types import SimpleNamespace
import pytest
from api_autodoc.ai import AIDescriber, AIResponseError
from api_autodoc.ai_structure import VERSION
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.platform import create_project, repo
from api_autodoc.generation_jobs import start_job, control
from test_generation_jobs import drain, unlock
from test_ai_structure import endpoint, response, install_fake


def completion(raw, finish='stop'):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish,message=SimpleNamespace(content=raw))],usage=SimpleNamespace(prompt_tokens=200,completion_tokens=50))


def test_minimal_schema_is_really_smaller(monkeypatch):
    def complete(**kw):
        schema=kw['response_format']['json_schema']['schema']
        assert schema['required']==['description']
        assert set(schema['properties'])=={'description'}
        payload=json.loads(kw['messages'][1]['content'])
        assert 'examples' not in payload and 'editorial_targets' not in payload
        assert kw['max_tokens']==900
        return completion('{"description":"Получает сведения о заказе."}')
    install_fake(monkeypatch,complete)
    result=AIDescriber('fake','folder').describe_metered(endpoint(),compact=True)
    assert result['description']=='Получает сведения о заказе.'
    assert result['source']=='yandexgpt' and result['context_compacted'] and result['enrichment']=={}


@pytest.mark.parametrize('raw,detail', [('{bad','invalid_json'),('{}','schema_mismatch'),('{"description":""}','empty_description'),('{"description":"<html>"}','unsafe_markup'),('{"description":"a","description":"b"}','duplicate_key'),('{"description":"FOLIO_TEST_SECRET_98d1"}','protected_content')])
def test_safe_diagnostic(monkeypatch,raw,detail):
    install_fake(monkeypatch,lambda **kw:completion(raw))
    with pytest.raises(AIResponseError) as err:
        AIDescriber('FOLIO_TEST_SECRET_98d1','folder').describe_metered(endpoint(),compact=True)
    assert err.value.reason=='ai_schema' and err.value.detail==detail
    assert raw not in str(err.value)


@pytest.mark.parametrize('raw', ['{"unknown":"not prose"}', '<script>alert(1)</script>', 'FOLIO_TEST_SECRET_98d1', ''])
def test_plain_does_not_bypass_content_checks(monkeypatch,raw):
    install_fake(monkeypatch,lambda **kw:completion(raw))
    with pytest.raises(AIResponseError):
        AIDescriber('FOLIO_TEST_SECRET_98d1','folder').describe_metered(endpoint(),plain=True)


def test_automatic_retries_progress_to_plain(tmp_path,monkeypatch,caplog):
    target='/items/10'; calls=[]
    def complete(**kw):
        payload=json.loads(kw['messages'][1]['content']); path=payload['path']
        fmt=kw.get('response_format'); mode='plain' if fmt is None else 'compact' if fmt['json_schema']['schema']['required']==['description'] else 'full'
        calls.append((path,mode))
        if path==target:
            if mode=='full':return completion('{"description":42}')
            if mode=='compact':return completion('broken json')
            return completion('Получает данные по указанному идентификатору.')
        assert mode=='full'
        return completion(json.dumps(response(payload)))
    install_fake(monkeypatch,complete)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='retry-test-secret',allow_offline_generation=False),SQLiteStore(tmp_path/'jobs.db'),LocalArtifacts(tmp_path/'objects'),AIDescriber('fake','folder'))
    spec={'openapi':'3.0.3','info':{'title':'Retry','version':'1.0'},'paths':{f'/items/{i:02}':{'get':{'summary':f'Operation {i}','responses':{'200':{'description':'OK'}}}} for i in range(19)}}
    aid=create_project(deps,{'spec':spec})['api_id']; job=start_job(deps,aid,schedule=False); jid=job['job_id']
    done=drain(deps,aid,jid)
    assert done['ai_format_version']==VERSION
    assert 'mode=compact detail=invalid_json' in caplog.text and 'broken json' not in caplog.text
    assert done['status']=='done' and done['processed']==done['ai_completed']==19
    assert len(done['result_keys'])==19 and done['attempts']==21
    assert done['tokens_charged']==21*250 and done['context_compacted']>=1
    assert [mode for path,mode in calls if path==target]==['full','compact','plain']
    assert all(calls.count((f'/items/{i:02}','full'))==1 for i in range(19))
    assert 'Получает данные по указанному идентификатору.' in deps[2].get(done['html_key']).decode()
    unlock(deps,aid);job2=start_job(deps,aid,schedule=False);done2=drain(deps,aid,job2['job_id'])
    assert done2['status']=='done' and done2['cache_hits']==19 and len(calls)==21

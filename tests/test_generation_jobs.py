# Автоматизированные проверки фоновой генерации и лимитов.
import base64
from dataclasses import replace
import json
import threading
import time
from types import SimpleNamespace

import pytest
from api_autodoc.config import Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.platform import create_project,repo,APIError,generate_project
from api_autodoc.service import dispatch
from api_autodoc.generation_jobs import (start_job,get_job,process_chunk,control,estimate,claim,
                                       begin_attempt,cache_key,public_job)


class MeteredAI:
    enabled=True
    model='test-model'
    folder='test-folder'
    def __init__(self):self.calls=[]
    def describe_metered(self,ep):
        self.calls.append(ep['key'])
        return {'description':'Описание '+ep['key'],'source':'yandexgpt','input_tokens':100,'output_tokens':20}


@pytest.fixture
def setup(tmp_path):
    ai=MeteredAI()
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,admin_token='job-test-secret'),SQLiteStore(tmp_path/'jobs.db'),LocalArtifacts(tmp_path/'objects'),ai)
    def project(count=9):
        spec={'openapi':'3.0.3','info':{'title':'Many methods','version':'1.0'},
              'paths':{f'/items/{i}':{'get':{'summary':f'Operation {i}','responses':{'200':{'description':'OK'}}}} for i in range(count)}}
        return create_project(deps,{'spec':spec})['api_id']
    return deps,ai,project


def drain(deps,api_id,job_id):
    for _ in range(2000):
        job=get_job(deps,api_id,job_id)
        if job['status']!='queued':return job
        process_chunk(deps,api_id,job_id,job['_ticket'])
    raise AssertionError('Job did not finish')


def unlock(deps,api_id):
    def change(tx):
        p=tx.get('apis',api_id);p['last_generation_at']=0;tx.put('apis',api_id,p)
    repo(deps[1]).transaction(change)


def call(deps,method,path,body=None):
    return dispatch(method,path,body,{'X-Admin-Token':'job-test-secret'},deps=deps)


def test_all_methods_more_than_four_and_hundred(setup):
    deps,ai,project=setup;api_id=project(113)
    job=start_job(deps,api_id,schedule=False)
    result=drain(deps,api_id,job['job_id'])
    assert result['status']=='done' and result['ai_mode']=='yandexgpt'
    assert result['processed']==result['ai_completed']==len(ai.calls)==113
    assert result['attempts']==113 and result['tokens_charged']==113*120
    assert result['input_tokens_known']==11300 and result['output_tokens_known']==2260
    html=deps[2].get(result['html_key']).decode()
    assert 'Описание GET /items/112' in html
    assert repo(deps[1]).get('apis',api_id)['latest_run_id']==job['job_id']


def test_budget_stops_before_request_and_resumes_without_redo(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(7)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    job=start_job(deps,api_id,{'max_tokens':1},schedule=False)
    paused=drain(deps,api_id,job['job_id'])
    assert paused['status']=='paused_budget' and not ai.calls and paused['attempts']==0
    assert paused['next_request_reserve']['tokens']>1
    control(deps,api_id,job['job_id'],'resume',{'max_tokens':50000})
    done=drain(deps,api_id,job['job_id'])
    assert done['status']=='done' and len(ai.calls)==7 and done['tokens_charged']==840


def test_currency_reservation_and_known_usage(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(2)
    deps=(replace(deps[0],ai_input_rub_per_million='100',ai_output_rub_per_million='200'),*deps[1:])
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    job=start_job(deps,api_id,{'max_rub':'0.000001'},schedule=False)
    assert drain(deps,api_id,job['job_id'])['status']=='paused_budget' and not ai.calls
    control(deps,api_id,job['job_id'],'resume',{'max_rub':'2'})
    done=drain(deps,api_id,job['job_id'])
    assert done['cost_known_micro']==done['cost_charged_micro']==28000
    assert public_job(done)['estimated_cost_rub']=='0.028'


def test_cache_completes_with_tiny_budget_and_no_repeat_requests(setup):
    deps,ai,project=setup;api_id=project(8)
    first=start_job(deps,api_id,schedule=False);assert drain(deps,api_id,first['job_id'])['status']=='done'
    unlock(deps,api_id)
    second=start_job(deps,api_id,{'max_tokens':1},schedule=False)
    result=drain(deps,api_id,second['job_id'])
    assert result['status']=='done' and result['cache_hits']==8 and result['attempts']==0
    assert result['tokens_charged']==0 and len(ai.calls)==8


def test_timeout_keeps_reservation_and_requires_explicit_retry(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(2)
    original=ai.describe_metered
    ai.describe_metered=lambda ep:(_ for _ in ()).throw(TimeoutError('SECRET provider response'))
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    job=start_job(deps,api_id,{'max_tokens':50000},schedule=False)
    paused=drain(deps,api_id,job['job_id'])
    assert paused['status']=='paused_error' and paused['tokens_charged']==paused['uncertain_tokens']>0
    held=paused['tokens_charged']
    assert 'SECRET' not in json.dumps(public_job(paused))
    assert public_job(paused)['failure_reason']=='ai_timeout'
    with pytest.raises(APIError) as err:control(deps,api_id,job['job_id'],'resume',{})
    assert err.value.status==409
    ai.describe_metered=original
    control(deps,api_id,job['job_id'],'resume',{'acknowledge_uncertain':True})
    result=drain(deps,api_id,job['job_id'])
    assert result['status']=='done' and result['attempts']==3
    assert 'failure_reason' not in public_job(result)
    assert result['tokens_charged']==held+240 and result['uncertain_tokens']==held


def test_duplicate_ticket_does_not_repeat_model_request(setup):
    deps,ai,project=setup;api_id=project(4)
    deps=(replace(deps[0],generation_chunk_methods=1),*deps[1:])
    job=start_job(deps,api_id,schedule=False);ticket=get_job(deps,api_id,job['job_id'])['_ticket']
    process_chunk(deps,api_id,job['job_id'],ticket)
    process_chunk(deps,api_id,job['job_id'],ticket)
    assert len(ai.calls)==1 and get_job(deps,api_id,job['job_id'])['processed']==1
    assert drain(deps,api_id,job['job_id'])['status']=='done' and len(ai.calls)==4


def test_cancel_inflight_accounts_usage_and_preserves_previous_document(setup):
    deps,ai,project=setup;api_id=project(5)
    prior=generate_project(deps,api_id);unlock(deps,api_id)
    # Меняем идентификатор модели, чтобы не использовать прежний кеш.
    ai.model='second-model'
    entered=threading.Event();release=threading.Event();original=ai.describe_metered
    def slow(ep):
        entered.set();assert release.wait(5);return original(ep)
    ai.describe_metered=slow
    job=start_job(deps,api_id,schedule=False);ticket=get_job(deps,api_id,job['job_id'])['_ticket']
    thread=threading.Thread(target=lambda:process_chunk(deps,api_id,job['job_id'],ticket));thread.start()
    try:
        assert entered.wait(5)
        duplicate=process_chunk(deps,api_id,job['job_id'],ticket)
        assert duplicate['status']=='running'
        control(deps,api_id,job['job_id'],'cancel')
    finally:release.set();thread.join(timeout=5)
    result=get_job(deps,api_id,job['job_id'])
    assert result['status']=='canceled' and result['attempts']==1 and result['tokens_charged']==120
    assert repo(deps[1]).get('apis',api_id)['latest_run_id']==prior['run_id']


def test_expired_lease_does_not_automatically_retry_paid_call(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(2)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    job=start_job(deps,api_id,schedule=False);private=get_job(deps,api_id,job['job_id'])
    owner=claim(deps,api_id,job['job_id'],private['_ticket'])
    snapshot=json.loads(deps[2].get(private['_snapshot_key']));ep=snapshot['doc']['endpoints'][0]
    assert begin_attempt(deps,private,owner,ep,cache_key(private,ep))
    def expire(tx):
        row=tx.get('runs',api_id,job['job_id']);row['_lease_until']=0;tx.put('runs',api_id,row,job['job_id'])
    repo(deps[1]).transaction(expire)
    assert public_job(get_job(deps,api_id,job['job_id']))['recovery_required']
    with pytest.raises(APIError):control(deps,api_id,job['job_id'],'resume')
    assert not ai.calls
    control(deps,api_id,job['job_id'],'resume',{'acknowledge_uncertain':True,'max_tokens':50000})
    result=drain(deps,api_id,job['job_id'])
    assert result['status']=='done' and result['uncertain_tokens']>0 and len(ai.calls)==2


def test_async_http_start_status_and_key_isolation(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(20);other=project(1)
    monkeypatch.setattr('api_autodoc.job_dispatch.dispatch',lambda *a:None)
    estimate_result=call(deps,'POST',f'/api/projects/{api_id}/generation/estimate',{})
    assert estimate_result['statusCode']==200 and json.loads(estimate_result['body'])['total']==20 and not ai.calls
    response=call(deps,'POST',f'/api/projects/{api_id}/generate',{})
    assert response['statusCode']==202
    job=json.loads(response['body'])
    for _ in range(3):
        status=call(deps,'GET',f'/api/projects/{api_id}/runs/{job["job_id"]}')
        assert status['statusCode']==200 and not ai.calls
        assert '_ticket' not in status['body'] and '_snapshot_key' not in status['body']
    assert call(deps,'GET',f'/api/projects/{other}/runs/{job["job_id"]}')['statusCode']==404
    assert dispatch('POST',f'/api/projects/{api_id}/runs/{job["job_id"]}/cancel',{}, {'X-Ingest-Key':'bad'},deps=deps)['statusCode']==401
    assert call(deps,'POST',f'/api/projects/{api_id}/spec',{'spec':{'openapi':'3.0.3','paths':{}}})['statusCode']==409
    assert call(deps,'POST',f'/api/projects/{api_id}/runs/{job["job_id"]}/cancel',{})['statusCode']==200


def test_real_local_worker_finishes_without_browser_polling(setup):
    deps,ai,project=setup;api_id=project(12)
    job=start_job(deps,api_id)
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        current=get_job(deps,api_id,job['job_id'])
        if current['status'] in ('done','failed','paused_error','paused_budget'):break
        time.sleep(.02)
    assert current['status']=='done' and len(ai.calls)==12


def test_signed_worker_messages_and_base64(monkeypatch,setup):
    from api_autodoc.job_dispatch import signed_message,worker_event
    deps,ai,project=setup;api_id=project(2)
    job=start_job(deps,api_id,schedule=False);private=get_job(deps,api_id,job['job_id'])
    event=signed_message(deps[0],api_id,job['job_id'],private['_ticket'])
    bad={**event,'signature':'bad'}
    assert worker_event(bad,deps)['statusCode']==403 and not ai.calls
    payload=base64.b64encode(json.dumps(event).encode()).decode()
    result=worker_event({'body':payload,'isBase64Encoded':True},deps)
    assert result['statusCode']==200 and len(ai.calls)==2
    assert worker_event(event,deps)['statusCode']==200 and len(ai.calls)==2


def test_cloud_dispatch_is_private_fixed_host_and_async(monkeypatch,setup):
    from api_autodoc import job_dispatch
    deps,ai,project=setup
    deps=(replace(deps[0],db_backend='ydb',generator_function_id='examplegenerator001'),*deps[1:])
    calls=[]
    class Response:
        def __init__(self,value,status=200):self.value=value;self.status=status
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self):return json.dumps(self.value).encode()
    def open_request(request,timeout):
        calls.append(request)
        return Response({'access_token':'mock-iam'}) if len(calls)==1 else Response({},202)
    monkeypatch.setattr(job_dispatch,'urlopen',open_request)
    job_dispatch.dispatch(deps,'api-one','a'*32,'ticket')
    assert calls[0].full_url.startswith('http://169.254.169.254/')
    assert calls[1].full_url=='https://functions.yandexcloud.net/examplegenerator001?integration=async'
    assert calls[1].get_header('Authorization')=='Bearer mock-iam'
    assert 'job-test-secret' not in calls[1].data.decode()


def test_snapshot_and_previous_document_survive_publish_failure(monkeypatch,setup):
    deps,ai,project=setup;api_id=project(2)
    prior=generate_project(deps,api_id);unlock(deps,api_id)
    job=start_job(deps,api_id,schedule=False)
    # Позднее поступившие журналы не меняют закреплённую выборку.
    row={'request_id':'later','timestamp':'2026-11-24T12:00:00Z','method':'GET','path':'/items/0','status_code':200,'duration_ms':5}
    assert call(deps,'POST',f'/api/projects/{api_id}/logs',row)['statusCode']==200
    original=deps[2].put
    def fail(key,*args,**kw):
        if key.endswith('documentation.md'):raise OSError('secret storage message')
        return original(key,*args,**kw)
    monkeypatch.setattr(deps[2],'put',fail)
    result=drain(deps,api_id,job['job_id'])
    assert result['status']=='paused_error' and result['failure_reason']=='storage' and result['requests']==0
    assert repo(deps[1]).get('apis',api_id)['latest_run_id']==prior['run_id']
    assert 'secret storage' not in json.dumps(public_job(result))


@pytest.mark.parametrize('options',[{'max_tokens':True},{'max_tokens':0},{'max_tokens':999999999},{'max_rub':1},{'max_token':100}])
def test_invalid_or_unpriced_budget_rejected_before_work(setup,options):
    deps,ai,project=setup;api_id=project(1)
    with pytest.raises(ValueError):start_job(deps,api_id,options,schedule=False)
    assert not ai.calls and not repo(deps[1]).get('apis',api_id).get('active_job_id')


def test_context_compaction_and_no_hidden_provider_retries(monkeypatch,setup):
    from api_autodoc.ai import AIDescriber,description_input
    import sys
    deps,ai,project=setup;api_id=project(1)
    job=start_job(deps,api_id,schedule=False);private=get_job(deps,api_id,job['job_id'])
    ep=json.loads(deps[2].get(private['_snapshot_key']))['doc']['endpoints'][0]
    ep['summary']='😀'*10000;ep['response_details']=[{'status':'200','description':'😀'*10000}]*100
    value=description_input(ep)
    assert len(json.dumps(value,ensure_ascii=False).encode())<=16000 and value['context_compacted']
    recorded={}
    class Client:
        def __init__(self,**kw):
            recorded.update(kw);self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def create(self,**kw):return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=__import__("json").dumps({"api_overview":"", "description":'Description', **{k: [] for k in ("parameters", "request_fields", "responses", "response_fields", "example_explanations", "observations")}}, ensure_ascii=False)))],usage=SimpleNamespace(prompt_tokens=100,completion_tokens=10))
    monkeypatch.setitem(sys.modules,'openai',SimpleNamespace(OpenAI=Client))
    result=AIDescriber('fake','folder').describe_metered(ep)
    assert result['input_tokens']==100 and result['output_tokens']==10 and recorded['max_retries']==0


def test_large_document_redirects_without_gateway_body(setup):
    from api_autodoc.platform import artifact_response
    deps,ai,project=setup
    class Objects:
        def get(self,key):return b'x'*1100000
        def download_url(self,key,typ):return 'https://storage.yandexcloud.net/private/temporary-signature'
    cloud=(replace(deps[0],db_backend='ydb'),deps[1],Objects(),ai)
    response=artifact_response(cloud,'apis/safe/runs/run/documentation.html','text/html')
    assert response['statusCode']==302 and response['body']=='' and response['headers']['Cache-Control']=='no-store'


def test_sync_http_also_respects_explicit_budget(setup):
    deps,ai,project=setup;api_id=project(2)
    response=call(deps,'POST',f'/api/projects/{api_id}/generate',{'async':False,'max_tokens':1})
    assert response['statusCode']==200
    assert json.loads(response['body'])['status']=='paused_budget' and not ai.calls


def test_local_recovery_uses_persisted_job_with_recreated_store(setup):
    from api_autodoc.job_dispatch import recover_local
    deps,ai,project=setup;api_id=project(5)
    job=start_job(deps,api_id,schedule=False)
    restarted=(deps[0],SQLiteStore(deps[1].path),deps[2],ai)
    recover_local(restarted)
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        result=get_job(restarted,api_id,job['job_id'])
        if result['status']=='done':break
        time.sleep(.02)
    assert result['status']=='done' and len(ai.calls)==5


def test_signed_async_event_passes_real_cloud_handler_without_network(monkeypatch,setup):
    import api_autodoc.service as service
    from api_autodoc.job_dispatch import signed_message
    deps,ai,project=setup;api_id=project(2)
    monkeypatch.setattr(service,'dependencies',lambda:deps)
    job=start_job(deps,api_id,schedule=False);private=get_job(deps,api_id,job['job_id'])
    event=signed_message(deps[0],api_id,job['job_id'],private['_ticket'])
    body=base64.b64encode(json.dumps(event).encode()).decode()
    answer=service.cloud_handler({'httpMethod':'POST','body':body,'isBase64Encoded':True},None)
    assert answer['statusCode']==200 and get_job(deps,api_id,job['job_id'])['status']=='done'
    assert len(ai.calls)==2


def test_first_document_cannot_disable_required_model(setup):
    deps,ai,project=setup;api_id=project(2)
    for operation in (estimate,start_job):
        with pytest.raises(APIError) as exc:
            operation(deps,api_id,{'use_ai':False})
        assert exc.value.status==400
    assert not ai.calls and not repo(deps[1]).list('runs',api_id,100)



def test_example_choice_keeps_stats_but_omits_examples(setup):
    from api_autodoc.platform import ingest
    from api_autodoc.generation_jobs import clean_snapshot
    deps,ai,project=setup;api_id=project(2)
    ingest(deps,api_id,[{'request_id':'one','timestamp':'2026-11-24T12:00:00Z','method':'GET','path':'/items/0','status_code':200,'duration_ms':5}])
    normal=clean_snapshot(deps,api_id)['doc']
    omitted=clean_snapshot(deps,api_id,{'include_examples':False})['doc']
    assert normal['endpoints'][0]['examples']
    assert omitted['total_requests']==normal['total_requests']==1
    assert not omitted['endpoints'][0]['examples'] and not omitted['documented_count']
    with pytest.raises(ValueError):clean_snapshot(deps,api_id,{'use_ai':'false'})

@pytest.mark.parametrize('encoding',['str','bytes'])
def test_raw_async_cloud_event(monkeypatch,setup,encoding):
    from api_autodoc import service,job_dispatch
    deps,ai,project=setup;api_id=project(1)
    job=start_job(deps,api_id,schedule=False)
    raw=json.dumps(job_dispatch.signed_message(deps[0],api_id,job['job_id'],get_job(deps,api_id,job['job_id'])['_ticket']))
    monkeypatch.setattr(service,'dependencies',lambda:deps)
    result=service.cloud_handler(raw.encode() if encoding=='bytes' else raw,None)
    assert result['statusCode']==200
    assert get_job(deps,api_id,job['job_id'])['status']=='done'
    assert service.cloud_handler(b'not json',None)['statusCode']==400
    forged=json.loads(raw);forged['signature']='fake'
    assert service.cloud_handler(json.dumps(forged),None)['statusCode']==403


def test_required_ai_unconfigured_rejects_estimate_and_start(setup):
    from api_autodoc.ai import AIDescriber
    deps,ai,project=setup;api_id=project(2)
    no_ai=(*deps[:3],AIDescriber())
    for action in ('generation/estimate','generate'):
        response=call(no_ai,'POST',f'/api/projects/{api_id}/{action}',{'async':True} if action=='generate' else {})
        assert response['statusCode']==503,response
        assert 'YandexGPT' in response['body']
    assert not repo(deps[1]).list('runs',api_id,100)
    assert not ai.calls


def test_required_ai_old_offline_job_cannot_publish(setup):
    deps,ai,project=setup;api_id=project(2)
    offline=(replace(deps[0],allow_offline_generation=True),*deps[1:])
    job=start_job(offline,api_id,{'use_ai':False},schedule=False)
    result=drain(deps,api_id,job['job_id'])
    assert result['status']=='failed'
    assert not repo(deps[1]).get('apis',api_id).get('latest_run_id')
    assert not ai.calls


def test_required_ai_model_failure_preserves_previous_document(setup):
    deps,ai,project=setup;api_id=project(2)
    previous=start_job(deps,api_id,schedule=False)
    assert drain(deps,api_id,previous['job_id'])['status']=='done'
    unlock(deps,api_id)
    class Broken(MeteredAI):
        model='different-model'
        def describe_metered(self,ep):raise RuntimeError('model unavailable')
    broken=(*deps[:3],Broken())
    job=start_job(broken,api_id,schedule=False)
    assert drain(broken,api_id,job['job_id'])['status']=='paused_error'
    assert repo(deps[1]).get('apis',api_id)['latest_run_id']==previous['job_id']


def test_direct_generation_preserves_automatic_server_limits(setup):
    deps,ai,project=setup;api_id=project(2)
    deps=(replace(deps[0],ai_input_rub_per_million='100',ai_output_rub_per_million='200'),*deps[1:])
    job=start_job(deps,api_id,{'async':True,'use_ai':True,'include_examples':True},schedule=False)
    assert job['budget']['max_tokens']==job['estimate']['suggested_max_tokens']
    assert job['budget']['max_rub']==job['estimate']['cost_upper_estimate_rub']
    assert not ai.calls
    assert drain(deps,api_id,job['job_id'])['status']=='done'


def test_async_snapshot_isolated_from_concurrent_settings_and_proxy_changes(setup):
    deps,ai,project=setup;api_id=project(2);base=f'/api/projects/{api_id}'
    job=start_job(deps,api_id,schedule=False)
    original=get_job(deps,api_id,job['job_id'])
    raw=deps[2].get(original['_snapshot_key'])
    assert call(deps,'PATCH',base,{'name':'Changed name','capture_bodies':True,'body_fields':['id']})['statusCode']==200
    assert call(deps,'PATCH',base,{'base_url':'https://example.com/v2','proxy_enabled':True})['statusCode']==200
    assert deps[2].get(original['_snapshot_key'])==raw
    assert json.loads(raw)['doc']['capture_policy']['enabled'] is False
    assert call(deps,'POST',base+'/spec',{'spec':{'openapi':'3.0.3','paths':{}}})['statusCode']==409
    assert call(deps,'DELETE',base,{'confirm':'Changed name'})['statusCode']==409
    result=drain(deps,api_id,job['job_id']);assert result['status']=='done'
    p=json.loads(call(deps,'GET',base)['body'])
    assert p['name']=='Changed name' and p['capture_bodies'] is True and p['proxy_enabled'] is True
    assert p['documentation_state']=='stale' and p['published']['run_id']==job['job_id']
    unlock(deps,api_id);new=start_job(deps,api_id,schedule=False)
    fresh=json.loads(deps[2].get(get_job(deps,api_id,new['job_id'])['_snapshot_key']))
    assert fresh['doc']['capture_policy']['enabled'] is True and fresh['doc']['api_name']=='Changed name'
    assert fresh['doc']['base_url']=='https://example.com/v2'

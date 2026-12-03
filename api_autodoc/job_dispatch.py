# Запускает фоновые задания локально или через Cloud Functions и организует восстановление.
"""Закрытый асинхронный вызов Cloud Functions или один локальный поток на сохранённое задание."""
from .dependencies import as_dependencies
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
from urllib.request import Request,build_opener,ProxyHandler
from .yandex_id import NoRedirect

def urlopen(request,timeout):
    return build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=timeout)

_local_lock=threading.Lock()
_local_workers=set()


def signed_message(cfg,api_id,job_id,ticket):
    value={'api_id':api_id,'job_id':job_id,'ticket':ticket}
    encoded=json.dumps(value,sort_keys=True,separators=(',',':'))
    return {'_autodoc_job':value,'signature':hmac.new(cfg.admin_token.encode(),encoded.encode(),hashlib.sha256).hexdigest()}


def dispatch(deps,api_id,job_id,ticket):
    deps = as_dependencies(deps)
    if deps.config.db_backend=='sqlite':
        key=(str(deps.store.path),api_id,job_id)
        with _local_lock:
            if key in _local_workers:return
            _local_workers.add(key)
        def work():
            from .generation_core import get_job,process_chunk
            unexpected_failure=False
            try:
                while True:
                    job=get_job(deps,api_id,job_id)
                    if job['status']!='queued':break
                    process_chunk(deps,api_id,job_id,job['_ticket'])
            except Exception:unexpected_failure=True
            finally:
                with _local_lock:_local_workers.discard(key)
                try:
                    current=get_job(deps,api_id,job_id)
                    if current['status']=='queued' and not unexpected_failure:dispatch(deps,api_id,job_id,current['_ticket'])
                except Exception:pass
        threading.Thread(target=work,name='autodoc-generation',daemon=True).start()
        return
    function_id=deps.config.generator_function_id
    if not re.fullmatch('[a-z0-9]{10,64}',function_id):raise ValueError('Set GENERATOR_FUNCTION_ID')
    metadata=Request('http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token',headers={'Metadata-Flavor':'Google'})
    with urlopen(metadata,timeout=3) as response:token=json.loads(response.read())['access_token']
    request=Request(f'https://functions.yandexcloud.net/{function_id}?integration=async',
                    data=json.dumps(signed_message(deps.config,api_id,job_id,ticket)).encode(),method='POST',
                    headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urlopen(request,timeout=5) as response:
        if response.status != 202:raise RuntimeError('Async invocation was not accepted')


def worker_event(event,deps):
    deps = as_dependencies(deps)
    value=event
    if isinstance(value,(str,bytes)):
        if len(value)>4096:return None
        try:value=json.loads(value)
        except (ValueError,TypeError):return None
    if not isinstance(value,dict):return None
    if '_autodoc_job' not in value:
        body=value.get('body')
        if not isinstance(body,(str,bytes)) or len(body)>4096:return None
        try:
            if value.get('isBase64Encoded'):body=base64.b64decode(body,validate=True)
            value=json.loads(body)
        except (ValueError,TypeError):return None
    if not isinstance(value,dict) or '_autodoc_job' not in value:return None
    from .http_response import respond
    if not deps.config.platform_enabled:return respond(503,{'error':'Платформа отключена'})
    message=value['_autodoc_job']
    if not isinstance(message,dict) or set(message)!={'api_id','job_id','ticket'} or any(not isinstance(v,str) or len(v)>128 for v in message.values()):return respond(403,{'error':'Invalid worker message'})
    expected=signed_message(deps.config,message['api_id'],message['job_id'],message['ticket'])['signature']
    if not hmac.compare_digest(str(value.get('signature','')).encode(),expected.encode()):return respond(403,{'error':'Invalid worker signature'})
    from .generation_core import get_job,process_chunk
    job=get_job(deps,message['api_id'],message['job_id'])
    if job['status']!='queued' or job['_ticket']!=message['ticket']:return respond(200,{'status':'duplicate_or_inactive'})
    process_chunk(deps,job['api_id'],job['job_id'],message['ticket'])
    current=get_job(deps,job['api_id'],job['job_id'])
    if current['status']=='queued':dispatch_job(deps,current)
    return respond(200,{'status':current['status'],'job_id':job['job_id']})


def recover_pending(deps, *, queued_after=30, retry_failed_dispatch=False):
    """Восстанавливаем сохранённые активные задания; не повторяем неподтверждённый вызов провайдера."""
    deps = as_dependencies(deps)
    import time
    from datetime import datetime
    from .generation_core import repository,set_state
    if not deps.config.platform_enabled:return {'queued':0,'paused':0,'canceled':0}
    repo=repository(deps);after='';counts={'queued':0,'paused':0,'canceled':0}
    while True:
        page=repo.transaction(lambda tx:tx.page('apis',after=after))
        if not page:break
        for row in page:
            try:
                project=json.loads(row['payload']);api_id=project['api_id'];job_id=project.get('active_job_id')
                if api_id!=row['ident']:raise ValueError('invalid project identity')
            except (ValueError,TypeError,KeyError,AttributeError):
                import logging
                logging.warning('Malformed project skipped by recovery')
                continue
            if not job_id:continue
            def recover(tx):
                p=tx.get('apis',api_id);j=tx.get('runs',api_id,job_id)
                if not p or p.get('active_job_id')!=job_id or not j or j.get('kind')!='generation_job':return None
                if j['status']=='queued':
                    try:age=time.time()-datetime.fromisoformat(j['updated_at'].replace('Z','+00:00')).timestamp()
                    except (KeyError,ValueError,TypeError):age=queued_after
                    if age<queued_after or (j.get('dispatch_failed') and not retry_failed_dispatch):return None
                    # Повтор того же билета безопасен: захват выполняется транзакционно.
                    return ('queued',j)
                if j['status']!='running' or j.get('_lease_until',0)>time.time():return None
                j.pop('_owner',None)
                pending=j.get('_inflight')
                if pending and not pending.get('uncertain'):
                    j['uncertain_tokens']+=pending['tokens'];pending['uncertain']=True
                if j.get('cancel_requested'):
                    state='canceled';set_state(tx,j,state,'Генерация отменена')
                elif pending:
                    state='paused';j['failure_reason']='ai_unknown';set_state(tx,j,'paused_error','Ответ ИИ не подтверждён. Можно продолжить задачу.')
                else:
                    state='queued';j['_ticket']=secrets.token_hex(24)
                    set_state(tx,j,state,'Продолжение после прерывания')
                tx.put('runs',api_id,j,job_id);return state,j
            result=repo.transaction(recover)
            if result:
                state,j=result;counts[state]+=1
                if state=='queued':dispatch_job(deps,j)
        after=page[-1]['ident']
    return counts


def recover_local(deps):
    deps = as_dependencies(deps)
    if deps.config.db_backend=='sqlite':return recover_pending(deps,queued_after=0)


def start_local_recovery(deps):
    import logging
    recover_local(deps)
    stop=threading.Event()
    def watch():
        while not stop.wait(15):
            try:recover_pending(deps)
            except Exception as exc:logging.warning('Generation recovery failed (%s)',type(exc).__name__)
    threading.Thread(target=watch,name='folio-job-recovery',daemon=True).start()
    return stop


def dispatch_job(deps,job):
    from .generation_core import repository
    from .analyzer import utcnow
    try:dispatch(deps,job['api_id'],job['job_id'],job['_ticket'])
    except Exception:
        def failed(tx):
            current=tx.get('runs',job['api_id'],job['job_id'])
            if current and current['status']=='queued' and current['_ticket']==job['_ticket']:
                current.update(message='Не удалось передать задачу исполнителю. Проверьте его настройки и нажмите «Продолжить».',dispatch_failed=True,updated_at=utcnow())
                tx.put('runs',job['api_id'],current,job['job_id'])
        repository(deps).transaction(failed)



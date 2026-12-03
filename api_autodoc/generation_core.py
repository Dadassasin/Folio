# Выполняет фоновые порции генерации, сохраняет контрольные точки и публикует результат.
"""Сохранённое состояние задания, выполнение с блокировкой конкурентов и публикация в существующей таблице runs.

Браузер не управляет платной работой. Локальный обработчик или подписанный закрытый
асинхронный вызов Cloud Functions получает защищённую аренду и сохраняет каждый метод.
"""
from .dependencies import as_dependencies
import hashlib
import logging
import json
import secrets
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from .ai import AIDescriber, AIResponseError, description_input, reservation, SYSTEM_PROMPT, VERSION, enrichment_for_endpoint, response_schema, attach_overview_context
from .analyzer import utcnow
from .generator import render_html, render_markdown
from .body_policy import filter_body
from .project_deletion import put_object, active

TERMINAL={'done','failed','canceled'}
PAUSED={'paused_budget','paused_error'}
LEASE_SECONDS=180
log=logging.getLogger(__name__)


def repository(deps):
    deps = as_dependencies(deps)
    from .project_access import repo
    return repo(deps.store)


def error(status,message):
    from .project_access import APIError
    raise APIError(status,message)


def model_identity(ai):
    return str(getattr(ai,'folder',''))+'/'+str(getattr(ai,'model',''))


def public_job(job):
    result={k:v for k,v in job.items() if not k.startswith('_') and k not in ('result_keys','log_ids')}
    if job.get('kind')=='generation_job':
        result['progress_pct']=round(job['processed']*100/job['total'],1) if job['total'] else (100 if job['status']=='done' else 0)
        result['pricing_configured']=job['pricing']['configured']
        result['estimated_cost_rub']=str(Decimal(job['cost_charged_micro'])/1000000) if job['pricing']['configured'] else None
        result['known_cost_rub']=str(Decimal(job['cost_known_micro'])/1000000) if job['pricing']['configured'] else None
        result['recovery_required']=job['status']=='running' and job.get('_lease_until',0)<time.time()
        pending=job.get('_inflight')
        result['inflight_tokens']=pending['tokens'] if pending and job['status']=='running' and not pending.get('uncertain') and not result['recovery_required'] else 0
        if pending and result['recovery_required'] and not pending.get('uncertain'):
            result['uncertain_tokens']+=pending['tokens']
        result['uncertain_request']=bool(pending and (pending.get('uncertain') or result['recovery_required']))
    return result


def get_job(deps,api_id,job_id):
    from .project_access import require_id
    require_id(api_id)
    if not isinstance(job_id,str) or len(job_id)!=32 or any(c not in '0123456789abcdef' for c in job_id):error(400,'Некорректный идентификатор задачи')
    job=repository(deps).get('runs',api_id,job_id)
    if not job or job.get('kind')!='generation_job':error(404,'Задача генерации не найдена')
    return job


def pricing(cfg):
    a=Decimal(cfg.ai_input_rub_per_million);b=Decimal(cfg.ai_output_rub_per_million)
    return {'input':str(a),'output':str(b),'configured':bool(a or b),'currency':'RUB'}


def cost_micro(prices,input_tokens,output_tokens):
    # Рубли за миллион токенов × токены = микрорубли.
    return int((Decimal(prices['input'])*input_tokens+Decimal(prices['output'])*output_tokens).to_integral_value(rounding=ROUND_CEILING))


def update_owned(deps,api_id,job_id,owner,operation):
    def update(tx):
        job=tx.get('runs',api_id,job_id)
        if not job or job.get('_owner')!=owner or job['status']!='running' or job.get('_lease_until',0)<=time.time():return None
        value=operation(tx,job)
        job['updated_at']=utcnow()
        if job['status']=='running':job['_lease_until']=time.time()+LEASE_SECONDS
        tx.put('runs',api_id,job,job_id)
        return job if value is None else value
    return repository(deps).transaction(update)


def set_state(tx,job,status,message):
    job.update(status=status,message=message,updated_at=utcnow(),_lease_until=0)
    project=tx.get('apis',job['api_id'])
    if project and project.get('active_job_id')==job['job_id']:
        project['generation_state']='ready' if status=='done' else status
        if status in TERMINAL:
            project.pop('active_job_id',None);project['generation_until']=0
        else:project['generation_until']=time.time()+86400
        tx.put('apis',job['api_id'],project)


def claim(deps,api_id,job_id,ticket):
    owner=secrets.token_hex(16)
    def acquire(tx):
        job=tx.get('runs',api_id,job_id)
        if not job or job.get('_ticket')!=ticket or job['status']!='queued':return None
        job.pop('dispatch_failed',None)
        job.pop('failure_reason',None)
        job.update(status='running',_owner=owner,_lease_until=time.time()+LEASE_SECONDS,updated_at=utcnow(),message='Обрабатываются методы API')
        project=tx.get('apis',api_id)
        if not project or project.get('active_job_id')!=job_id:return None
        from .accounts import allowed
        if not allowed(tx,project.get('owner_id','legacy')):
            set_state(tx,job,'canceled','Доступ к аккаунту ограничен');tx.put('runs',api_id,job,job_id);return None
        project.update(generation_state='running',generation_until=time.time()+86400);tx.put('apis',api_id,project)
        tx.put('runs',api_id,job,job_id)
        return owner
    return repository(deps).transaction(acquire)


def cache_key(job,ep):
    payload={'model_identity':job['model_identity'],'operation':ep['key'],'input':description_input(ep),'system_prompt':SYSTEM_PROMPT,'prompt_version':VERSION,'editorial_revision':2,'response_schema':response_schema()}
    fingerprint=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return f'apis/{job["api_id"]}/ai-cache/{fingerprint}.json'


def read_cache(deps,key):
    deps = as_dependencies(deps)
    try:
        value=json.loads(deps.artifacts.get(key))
        from .ai_structure import clean_text
        if value.get('source')!='yandexgpt' or not clean_text(value.get('description'),900):return None
        return result_value({**value,'description':clean_text(value['description'],900),'source':'yandexgpt'})
    except (FileNotFoundError,KeyError,ValueError,TypeError,AttributeError):return None


def result_value(value):
    result={'description':value['description'] if value['source']=='openapi' else value['description'][:900],
            'source':value['source']}
    if isinstance(value.get('enrichment'),dict):result['enrichment']=value['enrichment']
    if isinstance(value.get('api_overview'),str):result['api_overview']=value['api_overview'][:1200]
    if value.get('context_compacted'):result['context_compacted']=True
    return result


def begin_attempt(deps,job,owner,ep,key,mode='full'):
    deps = as_dependencies(deps)
    bounds=reservation(ep,mode);charge=bounds['input']+bounds['output'];cost=cost_micro(job['pricing'],bounds['input'],bounds['output'])
    def reserve(tx,current):
        from .accounts import allowed
        project=tx.get('apis',current['api_id'])
        if not project or not allowed(tx,project.get('owner_id','legacy')):
            set_state(tx,current,'canceled','Доступ к аккаунту ограничен');return False
        if current['cancel_requested']:
            set_state(tx,current,'canceled','Генерация отменена; прежняя документация сохранена');return False
        budget=current['budget']
        if current['tokens_charged']+charge>budget['max_tokens'] or (budget['max_cost_micro'] is not None and current['cost_charged_micro']+cost>budget['max_cost_micro']):
            current['next_request_reserve']={'tokens':charge,'cost_rub':str(Decimal(cost)/1000000) if current['pricing']['configured'] else None}
            set_state(tx,current,'paused_budget','Лимит бюджета достигнут. Увеличьте его и продолжите задачу.');return False
        from .security_limits import reserve_ai
        if not reserve_ai(tx,deps.config,project.get('owner_id','legacy'),charge):
            current['failure_reason']='account_quota'
            set_state(tx,current,'paused_error','Суточный лимит генерации исчерпан. Продолжите после 00:00 UTC.');return False
        current['attempts']+=1;current['tokens_charged']+=charge;current['cost_charged_micro']+=cost
        current['_inflight']={'index':current['processed'],'tokens':charge,'cost_micro':cost,'cache_key':key,'uncertain':False}
        current['current_method']=ep['method']+' '+ep['path']
        return True
    return update_owned(deps,job['api_id'],job['job_id'],owner,reserve)


def record_response(deps,job,owner,value):
    def record(tx,current):
        pending=current['_inflight']
        a=value.get('input_tokens');b=value.get('output_tokens')
        known=type(a)==int and type(b)==int and a>=0 and b>=0
        if known:
            actual=a+b;cost=cost_micro(current['pricing'],a,b)
            current['tokens_charged']+=actual-pending['tokens']
            current['cost_charged_micro']+=cost-pending['cost_micro']
            current['input_tokens_known']+=a;current['output_tokens_known']+=b;current['cost_known_micro']+=cost
        else:current['uncertain_tokens']+=pending['tokens']
        current['_completed_call']=result_value(value)
        current['_inflight']=None
    return update_owned(deps,job['api_id'],job['job_id'],owner,record)


def pre_send_failure(exc):
    """Только транспортные ошибки при установлении соединения или получении соединения из пула.

    Не повторяем автоматически таймаут чтения, записи или общий таймаут SDK.
    """
    seen=set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        cls=type(exc)
        if cls.__module__.split('.')[0] in ('httpx','httpcore'):
            if cls.__name__ in ('ReadTimeout','WriteTimeout','ReadError','WriteError','RemoteProtocolError'):
                return False
            if cls.__name__ in ('ConnectTimeout','ConnectError','PoolTimeout'):
                return True
        exc=exc.__cause__
    return False


def release_unsent(deps,api_id,job_id,owner,reason):
    """Подтверждённый сбой до отправки не расходует токены провайдера. Один повтор на метод."""
    def release(tx,j):
        pending=j['_inflight']
        j['tokens_charged']-=pending['tokens'];j['cost_charged_micro']-=pending['cost_micro']
        j['_inflight']=None
        retries=j.get('_safe_retries',0)
        if j['cancel_requested']:
            set_state(tx,j,'canceled','Генерация отменена');return False
        if retries>=1:
            j['failure_reason']=reason
            set_state(tx,j,'paused_error','Не удалось подключиться к YandexGPT.');return False
        j['_safe_retries']=retries+1
        j['safe_retries']=j.get('safe_retries',0)+1
        j['message']='Повтор подключения к YandexGPT'
        return True
    return update_owned(deps,api_id,job_id,owner,release)


def ai_failure_reason(exc):
    """Возвращаем фиксированное безопасное диагностическое сообщение; не раскрываем текст ответа провайдера."""
    if pre_send_failure(exc):return 'ai_connect'
    status=getattr(exc,'status_code',None)
    if status in (401,403):return 'ai_auth'
    if status in (400,404,422):return 'ai_request'
    if status==429:return 'ai_limit'
    if isinstance(status,int) and status>=500:return 'ai_service'
    name=type(exc).__name__
    if isinstance(exc,TimeoutError) or name in ('APITimeoutError','ReadTimeout','ConnectTimeout'):return 'ai_timeout'
    if isinstance(exc,ConnectionError) or name in ('APIConnectionError','ConnectError'):return 'ai_connection'
    if name=='AIResponseError':return getattr(exc,'reason','ai_response')
    if isinstance(exc,ValueError):return 'ai_response'
    return 'ai_unknown'


def uncertain_pause(deps,api_id,job_id,owner,reason='ai_unknown',usage=None,*,detail=None,mode=None):
    def pause(tx,job):
        pending=job.get('_inflight')
        a=getattr(usage,'prompt_tokens',None);b=getattr(usage,'completion_tokens',None)
        if pending and type(a)==int and type(b)==int and a>=0 and b>=0:
            job['tokens_charged']+=a+b-pending['tokens']
            cost=cost_micro(job['pricing'],a,b)
            job['cost_charged_micro']+=cost-pending['cost_micro'];job['cost_known_micro']+=cost
            job['input_tokens_known']+=a;job['output_tokens_known']+=b
            job['_inflight']=None
        elif pending and not pending.get('uncertain'):
            job['uncertain_tokens']+=pending['tokens'];pending['uncertain']=True
        job['failure_reason']=reason
        if mode=='compact' and reason in ('ai_length','ai_empty','ai_schema','ai_refusal','ai_response'):
            job['_plain_retry_index']=job['processed']
        set_state(tx,job,'paused_error','Ответ ИИ не подтверждён. Можно продолжить задачу.')
    log.warning('Generation paused: job=%s reason=%s mode=%s detail=%s',job_id,reason,mode or 'unknown',detail or 'none')
    return update_owned(deps,api_id,job_id,owner,pause)


def finish_publication(deps,job,owner,snapshot):
    deps = as_dependencies(deps)
    doc=snapshot['doc']
    if not deps.config.allow_offline_generation and not job['ai_enabled']:
        raise ValueError('YandexGPT required for publication')
    for ep,key in zip(doc['endpoints'],job['result_keys']):
        value=json.loads(deps.artifacts.get(key));ep['description']=value['description'];ep['description_source']=value['source']
        if value.get('enrichment'):ep['ai_enrichment']=enrichment_for_endpoint(ep,value['enrichment'])
        if ep.get('_api_overview_context') and value.get('api_overview'):
            from .ai_structure import clean_text
            doc['ai_overview_text']=clean_text(value['api_overview'],1200)
        ep['ai_context_compacted']=bool(job['ai_enabled'] and (value.get('context_compacted') or description_input(ep).get('context_compacted')))
        ep.pop('_api_overview_context',None)
    doc['ai_failures']=job.get('fallback_count',0)
    mode=('mixed' if job['ai_completed'] else 'fallback') if doc['ai_failures'] else 'yandexgpt' if job['ai_enabled'] and job['total'] else 'off'
    html=render_html(doc,{'yandexgpt':'YandexGPT','mixed':'YandexGPT и OpenAPI','fallback':'OpenAPI','off':'Без ИИ'}[mode])
    markdown=render_markdown(doc)
    prefix=f'apis/{job["api_id"]}/runs/{job["job_id"]}/publication-{owner}/'
    put_object(deps,job['api_id'],prefix+'documentation.html',html,'text/html; charset=utf-8')
    put_object(deps,job['api_id'],prefix+'documentation.md',markdown,'text/markdown; charset=utf-8')
    def publish(tx,current):
        if current['cancel_requested']:
            set_state(tx,current,'canceled','Генерация отменена; результат не опубликован');return
        project=tx.get('apis',current['api_id'])
        from .accounts import allowed
        if not project or not allowed(tx,project.get('owner_id','legacy')):
            set_state(tx,current,'canceled','Доступ к аккаунту ограничен');return
        if project.get('active_job_id')!=current['job_id'] or project['active_spec_id']!=current['spec_id']:error(409,'Результат устарел')
        tx.clear('stats',current['api_id'])
        for ep in doc['endpoints']:tx.put('stats',current['api_id'],ep,ep['key'])
        current.update(html_key=prefix+'documentation.html',markdown_key=prefix+'documentation.md',ai_mode=mode,
                       ai_failures=current.get('fallback_count',0),endpoints=current['total'],stage='done',finished_at=utcnow())
        set_state(tx,current,'done','Документация создана')
        project=tx.get('apis',current['api_id']);project.update(latest_run_id=current['job_id'],last_generated_at=utcnow())
        tx.put('apis',current['api_id'],project)
    current=update_owned(deps,job['api_id'],job['job_id'],owner,publish)
    if current and current['status']=='done':
        # Манифест вспомогательный; публикацией управляет указатель в БД.
        try:put_object(deps,job['api_id'],prefix+'manifest.json',json.dumps(public_job(current),ensure_ascii=False),'application/json')
        except Exception:pass


def process_chunk(deps,api_id,job_id,ticket,raise_errors=False):
    deps = as_dependencies(deps)
    owner=claim(deps,api_id,job_id,ticket)
    if owner is None:return public_job(get_job(deps,api_id,job_id))
    started=time.monotonic();steps=0
    try:
        job=get_job(deps,api_id,job_id);snapshot=json.loads(deps.artifacts.get(job['_snapshot_key']))
        if not deps.config.allow_offline_generation and not job['ai_enabled']:
            update_owned(deps,api_id,job_id,owner,lambda tx,j:set_state(tx,j,'failed','YandexGPT обязателен. Запустите новую генерацию.'))
            return public_job(get_job(deps,api_id,job_id))
        if job['ai_enabled'] and job.get('ai_format_version')!=VERSION:
            update_owned(deps,api_id,job_id,owner,lambda tx,j:set_state(tx,j,'failed','Формат генерации обновлён. Создайте новую документацию.'))
            return public_job(get_job(deps,api_id,job_id))
        if job['ai_enabled'] and (job['model_identity']!=model_identity(deps.ai) or not deps.ai.enabled or job['pricing']!=pricing(deps.config)):
            def config_pause(tx,j):
                j['failure_reason']='ai_config'
                set_state(tx,j,'paused_error','Настройки модели изменились. Восстановите настройки или начните новую задачу.')
            update_owned(deps,api_id,job_id,owner,config_pause)
            return public_job(get_job(deps,api_id,job_id))
        # Всегда разрешаем одну операцию; малая порция не должна откладываться бесконечно.
        window=getattr(deps.ai,'request_window',25)
        while steps<deps.config.generation_chunk_methods and (steps==0 and time.monotonic()-started<deps.config.generation_chunk_seconds or time.monotonic()-started+window<deps.config.generation_chunk_seconds):
            job=get_job(deps,api_id,job_id)
            if job['cancel_requested']:
                update_owned(deps,api_id,job_id,owner,lambda tx,j:set_state(tx,j,'canceled','Генерация отменена; предыдущая документация сохранена'))
                return public_job(get_job(deps,api_id,job_id))
            if job['processed']>=job['total']:break
            ep=snapshot['doc']['endpoints'][job['processed']]
            key=cache_key(job,ep)
            cached=False;paid_request=False
            value=job.get('_completed_call')
            if value is None and job['ai_enabled']:
                value=read_cache(deps,key);cached=value is not None
            from .secret_guard import credentials, contains, reject
            protected=credentials(deps.config)
            if value is not None and contains(value,protected):
                # Не публикуем и не используем повторно загрязнённый исторический результат кеша.
                def blocked_cache(tx,j):
                    j['failure_reason']='secret_detected'
                    set_state(tx,j,'failed','В сохранённом ответе обнаружен служебный секрет.')
                update_owned(deps,api_id,job_id,owner,blocked_cache)
                return public_job(get_job(deps,api_id,job_id))
            if value is None:
                if not job['ai_enabled']:value={'description':ep.get('contract_description') or ep['summary'],'source':'openapi'}
                else:
                    mode='full'
                    if job.get('compact_retry_index')==job['processed'] and isinstance(deps.ai,AIDescriber):
                        mode='plain' if job.get('_plain_retry_index')==job['processed'] else 'compact'
                    if not begin_attempt(deps,job,owner,ep,key,mode):return public_job(get_job(deps,api_id,job_id))
                    paid_request=True
                    try:
                        if mode!='full':
                            value=deps.ai.describe_metered(ep,compact=True,plain=mode=='plain')
                        elif hasattr(deps.ai,'describe_metered'):value=deps.ai.describe_metered(ep)
                        else:
                            description,source=deps.ai.describe(ep)
                            value={'description':description,'source':source,'input_tokens':None,'output_tokens':None}
                        reject(value,protected)
                        if value['source']!='yandexgpt' or not value['description'].strip():raise ValueError('AI did not produce a description')
                    except Exception as exc:
                        reason=ai_failure_reason(exc)
                        if pre_send_failure(exc):
                            log.warning('Generation connection failure: job=%s reason=%s',job_id,reason)
                            retry=release_unsent(deps,api_id,job_id,owner,reason)
                            if retry:
                                steps+=1
                                # Если времени мало, повтор переносится в новую порцию.
                                continue
                        else:
                            usage=getattr(exc,'usage',None)
                            detail=getattr(exc,'detail',None) if type(exc).__name__=='AIResponseError' else None
                            known=all(type(n) is int and n>=0 for n in (getattr(usage,'prompt_tokens',None),getattr(usage,'completion_tokens',None)))
                            recoverable=isinstance(deps.ai,AIDescriber) and isinstance(exc,AIResponseError) and reason in ('ai_schema','ai_empty','ai_length','ai_refusal','ai_response')
                            if recoverable:
                                log.warning('Generation content retry: job=%s mode=%s detail=%s',job_id,mode,detail or reason)
                                if mode=='plain' or detail in ('protected_content','sensitive_description') or reason=='ai_refusal':
                                    # Полностью отбрасываем ответ модели; не сохраняем и не публикуем отклонённое содержимое.
                                    from .ai_structure import clean_text
                                    safe=clean_text(ep.get('contract_description') or ep.get('summary'),900)
                                    if not safe or contains(safe,protected):safe='Описание метода приведено в исходной спецификации OpenAPI.'
                                    value={'description':safe,'source':'openapi','input_tokens':getattr(usage,'prompt_tokens',None),'output_tokens':getattr(usage,'completion_tokens',None),'context_compacted':True}
                                else:
                                    def advance(tx,current):
                                        pending=current['_inflight']
                                        if known:
                                            a=usage.prompt_tokens;b=usage.completion_tokens
                                            cost=cost_micro(current['pricing'],a,b)
                                            current['tokens_charged']+=a+b-pending['tokens'];current['cost_charged_micro']+=cost-pending['cost_micro']
                                            current['input_tokens_known']+=a;current['output_tokens_known']+=b;current['cost_known_micro']+=cost
                                        else:current['uncertain_tokens']+=pending['tokens']
                                        current['_inflight']=None;current['compact_retry_index']=current['processed']
                                        if mode=='compact':current['_plain_retry_index']=current['processed']
                                    if update_owned(deps,api_id,job_id,owner,advance) is None:return public_job(get_job(deps,api_id,job_id))
                                    steps+=1
                                    continue
                            else:
                                uncertain_pause(deps,api_id,job_id,owner,reason,usage,detail=detail,mode=mode)
                                if raise_errors:raise
                                return public_job(get_job(deps,api_id,job_id))
                        if pre_send_failure(exc):
                            if raise_errors:raise
                            return public_job(get_job(deps,api_id,job_id))
                    if record_response(deps,job,owner,value) is None:return public_job(get_job(deps,api_id,job_id))
                    try:
                        if value['source']=='yandexgpt':put_object(deps,api_id,key,json.dumps(result_value(value),ensure_ascii=False),'application/json')
                    except Exception:pass
            result_key=f'apis/{api_id}/runs/{job_id}/results/{job["processed"]}-{owner}.json'
            put_object(deps,api_id,result_key,json.dumps(result_value(value),ensure_ascii=False),'application/json')
            def checkpoint(tx,current):
                current['result_keys'].append(result_key);current['processed']+=1
                current['ai_completed']+=value['source']=='yandexgpt';current['cache_hits']+=cached
                if current['ai_enabled'] and value['source']=='openapi':current['fallback_count']=current.get('fallback_count',0)+1
                current['context_compacted']+=bool(value.get('context_compacted') or description_input(ep).get('context_compacted'))
                current.pop('_plain_retry_index',None);current.pop('compact_retry_index',None)
                current.pop('_completed_call',None);current.pop('next_request_reserve',None);current.pop('_safe_retries',None)
            if update_owned(deps,api_id,job_id,owner,checkpoint) is None:return public_job(get_job(deps,api_id,job_id))
            # Для контрольных точек кеша и режима без ИИ не нужен отдельный вызов функции каждые
            # три метода; ограничение фактического времени действует для каждой порции.
            steps+=int(paid_request)
        job=get_job(deps,api_id,job_id)
        if job['processed']==job['total']:
            current=update_owned(deps,api_id,job_id,owner,lambda tx,j:j.update(stage='publishing',message='Публикуется документация'))
            if current is not None:finish_publication(deps,current,owner,snapshot)
        else:
            def yield_job(tx,j):
                j['_ticket']=secrets.token_hex(24);set_state(tx,j,'queued','Продолжение генерации в следующей порции')
            update_owned(deps,api_id,job_id,owner,yield_job)
    except Exception as exc:
        from .resilience import DatabaseUnavailable
        if isinstance(exc,DatabaseUnavailable):
            # Сохраняем аренду и контрольную точку; таймер восстановления продолжит работу после восстановления БД.
            raise
        current=get_job(deps,api_id,job_id)
        if current.get('_inflight'):uncertain_pause(deps,api_id,job_id,owner)
        else:
            def fail(tx,j):
                j['failure_reason']='storage' if j.get('stage')=='publishing' or j.get('_completed_call') else 'generation_internal'
                set_state(tx,j,'paused_error',
                          'Генерация прервана. Проверьте конфигурацию и хранилище; прежний документ сохранён.')
            update_owned(deps,api_id,job_id,owner,fail)
        if raise_errors:raise
    return public_job(get_job(deps,api_id,job_id))



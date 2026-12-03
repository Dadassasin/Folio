# Создаёт задания генерации, контролирует состояние и бюджет обработки.
"""Сохраняемые задания генерации с бюджетом на существующей таблице runs.

Браузер не управляет платной работой. Локальный обработчик или подписанный закрытый
асинхронный вызов Cloud Functions получает защищённую аренду и сохраняет каждый метод.
"""
from .dependencies import as_dependencies
import json
import secrets
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from .ai import AIDescriber, reservation, VERSION, attach_overview_context
from .analyzer import utcnow
from .body_policy import filter_body
from .project_deletion import put_object, active

from .generation_core import (
    repository,
    error,
    model_identity,
    public_job,
    get_job,
    pricing,
    cost_micro,
    update_owned,
    set_state,
    claim,
    cache_key,
    read_cache,
    result_value,
    begin_attempt,
    record_response,
    pre_send_failure,
    release_unsent,
    ai_failure_reason,
    uncertain_pause,
    finish_publication,
    process_chunk,
    TERMINAL, PAUSED, LEASE_SECONDS,
)
from .job_dispatch import dispatch_job

def clean_snapshot(deps,api_id,options=None):
    deps = as_dependencies(deps)
    options={} if options is None else options
    if not isinstance(options,dict):raise ValueError('Параметры генерации должны быть объектом')
    for key in ('use_ai','include_examples'):
        if key in options and type(options[key]) is not bool:raise ValueError(key+': ожидается boolean')
    if not deps.config.allow_offline_generation:
        if options.get('use_ai') is False:error(400,'YandexGPT обязателен для генерации.')
        if not deps.ai.enabled:error(503,'YandexGPT не настроен. Обратитесь к администратору сервиса.')
    elif options.get('use_ai') is True and not deps.ai.enabled:raise ValueError('ИИ не подключён')
    from .project_logs import analyze
    project,metadata,doc,logs=analyze(deps,api_id)
    doc['platform_base_url']=deps.config.platform_base_url.rstrip('/')
    for ep in doc['endpoints']:
        ep['_body_fields']=project.get('body_fields',[])
        ep['examples']=[{**ex,'request':filter_body(ex['request'],ep,ex['status'],'request',ep['_body_fields']) if project.get('capture_bodies') else None,
                        'response':filter_body(ex['response'],ep,ex['status'],'response',ep['_body_fields']) if project.get('capture_bodies') else None}
                        for ex in ep['examples']]
    if not options.get('include_examples',True):
        for ep in doc['endpoints']:ep.update(examples=[],has_example=False)
        doc.update(documented_count=0,example_coverage_pct=0)
    from .secret_guard import credentials, redact
    doc=redact(doc,credentials(deps.config))
    attach_overview_context(doc)
    return {'doc':doc,'metadata':metadata,'log_ids':[row['request_id'] for row in logs],
            'ai_enabled':bool(deps.ai.enabled) and options.get('use_ai',True),'model_identity':model_identity(deps.ai)}


def estimate_snapshot(deps,snapshot):
    deps = as_dependencies(deps)
    cfg=deps.config;prices=pricing(cfg)
    modes=('full','compact','plain') if isinstance(deps.ai,AIDescriber) else ('full',)
    bounds=[reservation(ep,mode) for ep in snapshot['doc']['endpoints'] for mode in modes] if snapshot['ai_enabled'] else []
    tokens=sum(x['input']+x['output'] for x in bounds)
    cost=sum(cost_micro(prices,x['input'],x['output']) for x in bounds)
    return {'total':len(snapshot['doc']['endpoints']),'ai_enabled':snapshot['ai_enabled'],
            'max_new_requests':len(bounds),'token_upper_estimate':tokens,'server_token_limit':cfg.ai_max_job_tokens,
            'suggested_max_tokens':min(cfg.ai_max_job_tokens,max(tokens,1)),
            'cost_upper_estimate_rub':str(Decimal(cost)/1000000) if prices['configured'] else None,
            'pricing':prices,'cache_checked':False,
            'note':'Консервативная оценка без кеша, с резервом на повторные форматы. Счёт облака и расходы Functions/S3 в неё не входят.'}


def estimate(deps,api_id,options=None):
    deps = as_dependencies(deps)
    return {**estimate_snapshot(deps,clean_snapshot(deps,api_id,options)),'ai_available':bool(deps.ai.enabled)}


def budget_options(deps,options,suggestion,previous=None):
    deps = as_dependencies(deps)
    if not isinstance(options,dict):raise ValueError('Параметры генерации должны быть объектом')
    if set(options)-{'max_tokens','max_rub','async','acknowledge_uncertain','use_ai','include_examples'}:
        raise ValueError('Неизвестный параметр генерации; используйте max_tokens, max_rub и async')
    tokens=options.get('max_tokens',(previous or {}).get('max_tokens',suggestion))
    if type(tokens)!=int or not 1<=tokens<=deps.config.ai_max_job_tokens:
        raise ValueError(f'max_tokens: целое число от 1 до {deps.config.ai_max_job_tokens}')
    max_rub=options.get('max_rub',(previous or {}).get('max_rub'))
    micro=None
    if max_rub is not None and max_rub!='':
        if not pricing(deps.config)['configured']:raise ValueError('Сначала настройте тарифы ИИ на сервере; сейчас доступен лимит токенов')
        try:
            value=Decimal(str(max_rub))
            if not value.is_finite() or value<=0 or value>1000000:raise ValueError()
            micro=int((value*1000000).to_integral_value())
            if micro<1:raise ValueError()
        except (InvalidOperation,ValueError):raise ValueError('max_rub: положительная сумма до 1000000 RUB')
    return {'max_tokens':tokens,'max_rub':str(Decimal(micro)/1000000) if micro is not None else None,'max_cost_micro':micro}


def start_job(deps,api_id,options=None,schedule=True):
    from .project_access import get_project
    repo=repository(deps);project=get_project(repo,api_id)
    if project.get('active_job_id') or project.get('generation_until',0)>time.time():
        error(409,'У API уже есть незавершённая генерация')
    snapshot=clean_snapshot(deps,api_id,options)
    quote=estimate_snapshot(deps,snapshot)
    # Сохраняем автоматическое денежное ограничение, ранее передававшееся интерфейсом.
    # Обычный клиент больше не вычисляет и не показывает его; явные параметры API
    # сохраняют существующую семантику.
    effective_options=dict(options or {})
    if 'max_rub' not in effective_options and quote['pricing']['configured']:
        ceiling=Decimal(quote['cost_upper_estimate_rub'])
        if ceiling>0:effective_options['max_rub']=str(min(ceiling,Decimal('1000000')))
    limits=budget_options(deps,effective_options,quote['suggested_max_tokens'])
    job_id=uuid.uuid4().hex
    prefix=f'apis/{api_id}/runs/{job_id}/'
    # Снимок неизменяем: поздние журналы и настройки не могут незаметно изменить задание.
    put_object(deps,api_id,prefix+'input.json',json.dumps(snapshot,ensure_ascii=False),'application/json; charset=utf-8')
    job={'kind':'generation_job','api_id':api_id,'job_id':job_id,'run_id':job_id,
         'created_at':utcnow(),'updated_at':utcnow(),'spec_id':snapshot['metadata']['spec_id'],
         'spec_sha256':snapshot['metadata']['sha256'],'version':snapshot['doc']['version'],
         'status':'queued','stage':'descriptions','total':quote['total'],'processed':0,'ai_completed':0,
         'cache_hits':0,'attempts':0,'tokens_charged':0,'input_tokens_known':0,'output_tokens_known':0,
         'uncertain_tokens':0,'cost_charged_micro':0,'cost_known_micro':0,'context_compacted':0,
         'pricing':quote['pricing'],'budget':limits,'estimate':quote,'result_keys':[],
         'budget_history':[{'at':utcnow(),'max_tokens':limits['max_tokens'],'max_rub':limits['max_rub']}],
         '_snapshot_key':prefix+'input.json','_ticket':secrets.token_hex(24),'_lease_until':0,
         'ai_enabled':snapshot['ai_enabled'],'model_identity':snapshot['model_identity'],'ai_format_version':VERSION,
         'requests':snapshot['doc']['total_requests'],'sample_log_count':snapshot['doc'].get('stored_logs',0),
         'settings_fingerprint':snapshot['doc'].get('settings_fingerprint'),'cancel_requested':False,'message':'Задача поставлена в очередь'}
    def create(tx):
        project=tx.get('apis',api_id)
        if not project or project.get('status')!='active':error(404,'API недоступен')
        from .accounts import require_active
        require_active(tx,project.get('owner_id','legacy'))
        if project.get('active_job_id') or project.get('generation_until',0)>time.time():error(409,'У API уже есть незавершённая генерация')
        if project.get('active_spec_id')!=job['spec_id']:error(409,'Спецификация изменилась; повторите запуск')
        from .project_access import settings_fingerprint
        if settings_fingerprint(project)!=job['settings_fingerprint']:error(409,'Настройки примеров изменились; повторите подготовку генерации')
        if project.get('last_generation_at',0)>time.time()-5:error(429,'Повторите генерацию через несколько секунд')
        project.update(active_job_id=job_id,generation_token=job_id,generation_state='queued',generation_until=time.time()+86400,last_generation_at=time.time())
        tx.put('runs',api_id,job,job_id);tx.put('apis',api_id,project)
    from .project_access import APIError
    try:
        repo.transaction(create)
    except APIError:
        from .project_deletion import discard_uncommitted
        discard_uncommitted(deps, prefix+'input.json')
        raise
    if schedule:dispatch_job(deps,job)
    return public_job(get_job(deps,api_id,job_id))


def control(deps,api_id,job_id,action,options=None):
    deps = as_dependencies(deps)
    options=options or {};get_job(deps,api_id,job_id)
    def change(tx):
        active(tx,api_id)
        job=tx.get('runs',api_id,job_id)
        if not job:error(404,'Задача не найдена')
        if job['status'] in TERMINAL:error(409,'Задача уже завершена')
        running=job['status']=='running' and job.get('_lease_until',0)>time.time()
        if action=='cancel':
            job['cancel_requested']=True
            if not running and job.get('_inflight') and not job['_inflight'].get('uncertain'):
                job['uncertain_tokens']+=job['_inflight']['tokens'];job['_inflight']['uncertain']=True
            if not running:set_state(tx,job,'canceled','Задача отменена; прежняя документация сохранена')
            else:job['message']='Отмена запрошена. Текущий запрос ИИ может завершиться и учитывается в расходах.'
        elif action=='resume':
            if job['ai_enabled'] and job.get('ai_format_version')!=VERSION:error(409,'Формат генерации обновлён. Отмените старую задачу и начните новую.')
            if not deps.config.allow_offline_generation:
                if not job['ai_enabled']:error(409,'Отмените старую задачу и запустите генерацию с YandexGPT.')
                if not deps.ai.enabled:error(503,'YandexGPT не настроен. Обратитесь к администратору сервиса.')
            if running:error(409,'Задача ещё выполняется')
            pending=job.get('_inflight')
            if pending:
                if options.get('acknowledge_uncertain') is not True:error(409,'Отметьте подтверждение перед повтором запроса с неизвестной стоимостью')
                if not pending.get('uncertain'):job['uncertain_tokens']+=pending['tokens']
                job['_inflight']=None
            # При изменении цены требуется новое задание; бюджеты не пересчитывают старые расходы.
            if pricing(deps.config)!=job['pricing']:error(409,'Тарифы изменились; отмените задачу и создайте новую')
            limits=budget_options(deps,options,job['budget']['max_tokens'],job['budget'])
            if limits['max_tokens']<job['tokens_charged'] or (limits['max_cost_micro'] is not None and limits['max_cost_micro']<job['cost_charged_micro']):
                error(400,'Новый бюджет меньше уже учтённого расхода')
            job.update(budget=limits,cancel_requested=False,_ticket=secrets.token_hex(24))
            job.setdefault('budget_history',[]).append({'at':utcnow(),'max_tokens':limits['max_tokens'],
                'max_rub':limits['max_rub'],'acknowledge_uncertain':options.get('acknowledge_uncertain') is True})
            job.pop('dispatch_failed',None)
            if job.get('failure_reason') in ('ai_response','ai_length','ai_schema','ai_empty','ai_refusal'):job['compact_retry_index']=job['processed']
            job.pop('failure_reason',None)
            job.pop('_safe_retries',None)
            set_state(tx,job,'queued','Продолжение задачи запрошено')
        else:error(404,'Действие не найдено')
        tx.put('runs',api_id,job,job_id)
        return job
    job=repository(deps).transaction(change)
    if action=='resume':dispatch_job(deps,job)
    return public_job(get_job(deps,api_id,job_id))


def synchronous(deps,api_id,options=None):
    job=start_job(deps,api_id,options,schedule=False)
    while True:
        current=get_job(deps,api_id,job['job_id'])
        if current['status']!='queued':return public_job(current)
        process_chunk(deps,api_id,job['job_id'],current['_ticket'],raise_errors=True)



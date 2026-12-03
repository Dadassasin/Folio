# Принимает журналы проекта и подготавливает их к дальнейшей обработке.
"""Приём журналов и подготовка входных данных генерации с учётом политики."""
from .dependencies import as_dependencies
import json
from .analyzer import calculate
from .project_access import APIError, repo, get_project, settings_fingerprint
from .project_specs import load_spec
from .ingestion import normalize_log, MAX_BATCH
from .body_policy import filter_body

def ingest(deps,api_id,rows,source="direct",proxy_error=None,contract_inputs=None):
    deps = as_dependencies(deps)
    repository=repo(deps.store)
    project=get_project(repository,api_id)
    _,spec=load_spec(deps,project)
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_BATCH: raise ValueError('Пакет должен содержать от 1 до 100 записей')
    from .secret_guard import credentials, reject, redact as redact_secrets
    protected=credentials(deps.config);valid=[]; errors=[]
    for index,row in enumerate(rows):
        try:
            normalized=normalize_log(row,project,spec);normalized["source"]=source
            if proxy_error:normalized["proxy_error"]=proxy_error
            from .contract_check import check_exchange
            normalized["contract_check"]=check_exchange({**row,**normalized},project,spec,normalized["route"] if normalized["documented"] else None,inputs=contract_inputs,proxy_error=proxy_error)
            reject([normalized['request_id'],normalized['path'],normalized['route']],protected)
            for field in ('request_json','response_json'):
                normalized[field]=json.dumps(redact_secrets(json.loads(normalized[field]),protected),ensure_ascii=False)
            normalized['contract_check']=redact_secrets(normalized['contract_check'],protected)
            valid.append(normalized)
        except ValueError as exc: errors.append({'index':index+1,'error':str(exc)})
    def save(tx):
        current=tx.get('apis',api_id)
        if not current or current.get('status')!='active': raise APIError(409,'Проект недоступен для журналов')
        if settings_fingerprint(current)!=settings_fingerprint(project) or current['active_spec_id']!=project['active_spec_id']:raise APIError(409,'Настройки API изменились. Повторите отправку журнала')
        from .accounts import require_active
        require_active(tx,current.get('owner_id','legacy'))
        inserted=0; skipped=0;latest=current.get('last_log_at','')
        for row in valid:
            if tx.get('logs',api_id,row['request_id']): skipped+=1
            else:
                limit=deps.config.max_logs_per_project
                if limit and current.get('log_count',0)+inserted>=limit:raise APIError(429,'Достигнут лимит журнала. Очистите старые записи.')
                tx.put('logs',api_id,row,row['request_id']); inserted+=1;latest=max(latest,row['created_at'])
        current['log_count']=current.get('log_count',0)+inserted
        if inserted:
            current['last_log_at']=latest
            current['journal_revision']=current.get('journal_revision',0)+1
        tx.put('apis',api_id,current)
        return {'imported':inserted,'skipped':skipped,'invalid':len(errors),'errors':errors}
    return repository.transaction(save)


def sanitize_rows(logs,project,spec):
    """Повторно применяем текущую политику сохранения к историческим примерам перед использованием в API, интерфейсе или ИИ."""
    from .ingestion import match_route
    endpoints={(ep['method'],ep['path']):ep for ep in spec['endpoints']}
    for row in logs:
        route=match_route(row['method'],row.get('path',row['route']),spec,project.get('base_url',''))
        endpoint=endpoints.get((row['method'],route))
        from .contract_check import current_check
        row["_historical_violation"]=(row.get("contract_check") or {}).get("state")=="violation"
        row["contract_check"]=current_check(row,project,route)
        for key,direction in (('request_json','request'),('response_json','response')):
            try:value=json.loads(row.get(key) or 'null')
            except (ValueError,TypeError):value=None
            clean=filter_body(value,endpoint,row['status_code'],direction,project.get('body_fields',[])) if project.get('capture_bodies') else None
            row[key]=json.dumps(clean,ensure_ascii=False)
    return logs


def analyze(deps,api_id):
    deps = as_dependencies(deps)
    project=get_project(repo(deps.store),api_id)
    metadata,spec=load_spec(deps,project)
    logs=repo(deps.store).list('logs',api_id,3000)
    # Повторно сопоставляем маршруты с активным контрактом, сохраняя исходные пути.
    from .ingestion import match_route
    for row in logs:
        matched=match_route(row['method'],row.get('path',row['route']),spec,project['base_url'])
        row['documented']=bool(matched); row['route']=matched or row.get('path',row['route'])
    sanitize_rows(logs,project,spec)
    doc=calculate(spec,logs)
    from .contract_check import summarize
    doc["contract_summary"], findings=summarize(logs,project,spec)
    from collections import Counter, defaultdict
    actual_statuses=defaultdict(Counter)
    for row in logs:
        if not row.get('proxy_error'):actual_statuses[(row['method'],row['route'])][str(row['status_code'])]+=1
    for ep in doc["endpoints"]:
        key=(ep["method"],ep["path"])
        ep["contract_findings"]=findings.get(key,[])
        ep["observed_status_counts"]=dict(actual_statuses[key])
    doc['unknown_routes']=[{'method':row['method'],'path':row.get('path',row['route']),'status':row['status_code']}
                           for row in logs if not row['documented']][:100]
    # Активность охватывает всю загруженную выборку, включая отсутствующие в OpenAPI маршруты.
    doc['activity_summary']={'count':len(logs),
        'errors':sum(int(row['status_code']) >= 400 for row in logs),
        'avg_ms':round(sum(float(row['duration_ms']) for row in logs)/len(logs),2) if logs else None,
        'unknown_count':sum(not row['documented'] for row in logs)}
    doc['settings_fingerprint']=settings_fingerprint(project)
    doc['capture_policy']={'enabled':project.get('capture_bodies',False),'fields':project.get('body_fields',[]),'mode':'manual' if project.get('body_fields') else 'openapi'}
    doc['api_id']=api_id; doc['api_name']=project['name']; doc['base_url']=project['base_url']
    doc['spec_id']=metadata['spec_id']; doc['sample_size']=len(logs); doc['stored_logs']=project.get('log_count',0)
    return project,metadata,doc,logs

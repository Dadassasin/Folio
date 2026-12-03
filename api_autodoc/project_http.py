# Обрабатывает HTTP-маршруты проектов и связанных операций.
"""Маршруты API проекта. Доступ проверяется один раз перед передачей профильным обработчикам."""
import hmac
import re
import secrets
import time
from .http_response import respond
from .session import admin
from .analyzer import utcnow
from .project_access import APIError, repo, digest, public, project_view, get_project, all_projects, owns, require_owner
from .project_specs import spec_input, text_field, validate_settings, create_project, update_spec, load_spec
from .project_logs import ingest, analyze
from .ingestion import normalize_log, import_rows, MAX_BATCH
from .generator import render_html

def handle_projects(method,path,body,headers,deps,query=""):
    cfg,store,files,ai=deps
    repository=repo(store)
    if path=='/api/spec/fetch' and method=='POST':
        admin(headers,cfg,method,store=store)
        from .spec_download import fetch_spec
        return respond(200,fetch_spec(cfg,text_field(body,'url',limit=2048) if isinstance(body,dict) else ''))
    if path=='/api/spec/validate' and method=='POST':
        admin(headers,cfg,method,store=store); _,spec=spec_input(body)
        return respond(200,{'title':spec['title'],'version':spec['version'],'endpoints':len(spec['endpoints']),
            'base_url':spec['server_inventory']['recommended_url'],'server_inventory':spec['server_inventory'],
            'source_url':spec['source_url'],'openapi_version':spec['compatibility']['openapi_version'],'compatibility':spec.get('compatibility',{})})
    if path=='/api/projects':
        owner=admin(headers,cfg,method,store=store)
        if method=='GET': return respond(200,project_list(repository,owner))
        if method=='POST': return respond(201,create_project(deps,body,owner_id=owner))
        raise APIError(405,'Метод не поддерживается')
    match=re.fullmatch(r'/api/projects/([^/]+)(?:/(.*))?',path)
    if not match: raise APIError(404,'Маршрут не найден')
    api_id,action=match.groups()
    if action is None and method=='DELETE':
        owner=admin(headers,cfg,method,store=store)
        if not isinstance(body,dict): raise ValueError('Ожидается JSON-объект')
        from .project_deletion import delete_project
        return respond(200,delete_project(deps,api_id,body.get('confirm'),owner_id=owner))
    owner=None
    from .accounts import check_active
    log_write=method=='POST' and action in ('logs','logs/batch','logs/import')
    if log_write and headers.get('x-ingest-key'):
        project=get_project(repository,api_id)
        if not hmac.compare_digest(digest(str(headers['x-ingest-key'])),project.get('ingest_hash','')): raise APIError(403,'Неверный ключ отправки журналов')
        check_active(store,project.get('owner_id','legacy'))
    else:
        owner=admin(headers,cfg,method,store=store)
        project=require_owner(get_project(repository,api_id),owner)
    from .secret_guard import credentials, reject
    if method in ('POST','PATCH','PUT') and action not in ('logs','logs/batch','logs/import','logs/preview'):
        reject(body,credentials(cfg))
    if action in (None,'token','share'):
        return settings_route(method,action,body,deps,repository,api_id,project,owner)
    if action=='spec' or action.startswith('spec/'):
        return spec_route(method,action,body,deps,repository,api_id,project,owner)
    if action=='stats' or action=='logs' or action.startswith('logs/'):
        return logs_route(method,action,body,deps,repository,api_id,project,owner,query)
    if action=='document-preview':
        return preview_route(method,deps,api_id)
    return generation_route(method,action,body,deps,repository,api_id,project)


def project_list(repository,owner):
    """Изолируем некорректные сводки проектов только в этом списке для чтения.
    Не пропускаем записи при проверке квот, авторизации или удалении.
    """
    import json,logging
    from .project_access import ID
    result=[];partial=False;after=''
    while True:
        rows=repository.transaction(lambda tx:tx.page('apis',after=after),read_only=True)
        if not rows:break
        for row in rows:
            try:
                p=json.loads(row['payload'])
                if not isinstance(p,dict):raise ValueError('invalid project')
                if not owns(p,owner) or p.get('status')=='deleted':continue
                if p.get('api_id')!=row['ident'] or not ID.fullmatch(p['api_id']) or not isinstance(p.get('name'),str):raise ValueError('invalid project')
                view=project_view(repository,p) if p.get('status')=='active' else {k:p.get(k) for k in ('api_id','name','status')}
                result.append(view)
            except (ValueError,TypeError,KeyError,AttributeError):
                partial=True;logging.warning('Malformed project summary skipped')
            if len(result)>=1000:return {'projects':result,**({'partial':True} if partial else {})}
        after=rows[-1]['ident']
    return {'projects':result,**({'partial':True} if partial else {})}


def settings_route(method,action,body,deps,repository,api_id,project,owner):
    cfg,store,files,ai=deps
    if action=='share':
        if method=='GET':return respond(200,{'token':project.get('share_token','')})
        if method!='POST' or not isinstance(body,dict) or body.get('mode') not in ('enable','disable','rotate'):
            raise APIError(400,'Некорректное действие')
        from .project_deletion import active
        from .accounts import require_active
        def share_change(tx):
            current=active(tx,api_id);require_owner(current,owner);require_active(tx,owner)
            mode=body['mode']
            if mode=='disable':current.pop('share_token',None)
            else:
                if not current.get('latest_run_id'):raise APIError(409,'Сначала создайте документацию')
                if mode=='rotate' or not current.get('share_token'):current['share_token']=secrets.token_urlsafe(32)
            tx.put('apis',api_id,current)
            return {'token':current.get('share_token','')}
        return respond(200,repository.transaction(share_change))
    if action is None:
        if method=='GET':
            result={**project_view(repository,project),'dashboard_url':cfg.datalens_dashboard_url if owner=='legacy' else '','public_documents':cfg.public_documents,'platform_base_url':cfg.platform_base_url.rstrip('/'),'proxy_available':cfg.proxy_enabled}
            from .resilience import StorageUnavailable
            try:
                _,spec=load_spec(deps,project)
                result['server_inventory']=spec['server_inventory'];result['source_url']=spec['source_url']
                if project.get('proxy_enabled'):
                    result['proxy_example_path']=next((ep['path'] for ep in spec['endpoints'] if ep['method']=='GET' and re.fullmatch(r'/[A-Za-z0-9._~/-]*',ep['path'])), '')
            except (StorageUnavailable,FileNotFoundError):
                # Сохраняем метаданные и настройки проекта. Не выдумываем список серверов
                # и не сбрасываем исходный URL, если артефакт невозможно прочитать.
                result['storage_unavailable']=True
                meta=repository.get('specs',api_id,project['active_spec_id']) or {}
                result['source_url']=meta.get('source_url','')
                result['server_inventory']=None
            return respond(200,result)
        if method=='PATCH':
            if not isinstance(body,dict): raise ValueError('Ожидается JSON-объект')
            from .project_deletion import active
            def change(tx):
                current=active(tx,api_id)
                require_owner(current,owner)
                from .accounts import require_active
                require_active(tx,owner)
                if not current.get('active_job_id') and current.get('generation_until',0)>time.time(): raise APIError(409,'Дождитесь завершения генерации или отмените задачу')
                for key in ('name','description','author'):
                    if key in body: current[key]=text_field(body,key,limit=2000 if key=='description' else 200)
                settings=validate_settings(body,current)
                changed=settings['base_url']!=current.get('base_url','')
                current.update(settings)
                if changed:current['proxy_enabled']=False
                if 'proxy_enabled' in body:
                    if type(body['proxy_enabled'])!=bool:raise ValueError('Некорректная настройка прокси')
                    if body['proxy_enabled']:
                        if not cfg.proxy_enabled:raise APIError(503,'Прокси отключён в конфигурации сервера')
                        from .proxy import target_parts
                        target_parts(cfg,current['base_url'])
                    current['proxy_enabled']=body['proxy_enabled']
                token=None
                if body.get('proxy_enabled') is True and not current.get('ingest_hash'):
                    token=secrets.token_urlsafe(32);current['ingest_hash']=digest(token)
                current['updated_at']=utcnow(); tx.put('apis',api_id,current)
                return {**public(current),**({'ingest_key':token} if token else {})}
            return respond(200,repository.transaction(change))
    if action=='token' and method=='POST':
        if not isinstance(body,dict):raise ValueError('Ожидается JSON-объект')
        initialize=body.get('initialize',False)
        if type(initialize)!=bool:raise ValueError('initialize: boolean')
        token=secrets.token_urlsafe(32)
        def rotate(tx):
            from .project_deletion import active
            current=active(tx,api_id)
            if initialize and current.get('ingest_hash'):raise APIError(409,'Ключ уже существует. Используйте его или подтвердите замену.')
            current['ingest_hash']=digest(token);tx.put('apis',api_id,current)
        repository.transaction(rotate)
        return respond(200,{'ingest_key':token,'key_configured':True})
    raise APIError(405,'Метод не поддерживается')


def spec_route(method,action,body,deps,repository,api_id,project,owner):
    cfg,store,files,ai=deps
    if action=='spec/restore-draft' and method=='POST':
        if not isinstance(body,dict):raise ValueError('Ожидается JSON-объект')
        version_id=text_field(body,'spec_id',limit=128)
        record=repository.get('specs',api_id,version_id)
        if not record:raise APIError(404,'Версия спецификации не найдена')
        return respond(200,{'yaml':files.get(record['object_key']).decode('utf-8-sig'),'source_url':record.get('source_url','')})
    if action=='spec/preview' and method=='POST':
        _,candidate=spec_input(body);_,previous=load_spec(deps,project)
        from .contract import compare_specs
        return respond(200,{'version':candidate['version'],'base_spec_id':project['active_spec_id'],'endpoints':len(candidate['endpoints']),
            'comparison':compare_specs(previous,candidate),'source_url':candidate['source_url'],'server_inventory':candidate['server_inventory'],'compatibility':candidate.get('compatibility',{})})
    if action=='spec':
        if method=='POST': return respond(200,update_spec(deps,api_id,body,owner_id=owner))
        if method=='GET': return respond(200,repository.get('specs',api_id,project['active_spec_id']))
    if action=='spec/versions' and method=='GET': return respond(200,{'versions':repository.list('specs',api_id,1000)})
    raise APIError(405,'Метод не поддерживается')


def logs_route(method,action,body,deps,repository,api_id,project,owner,query):
    if action=='logs/revision' and method=='GET':
        return respond(200,{key:project.get(key) for key in ('log_count','last_log_at','logs_revision','journal_revision','active_spec_id')})
    if action=='logs/preview' and method=='POST':
        rows=import_rows(body);_,spec=load_spec(deps,project);valid=[];errors=[];duplicates=0
        normalized=[]
        for index,row in enumerate(rows):
            try: normalized.append(normalize_log(row,project,spec))
            except ValueError as exc:errors.append({'index':index+1,'error':str(exc)})
        def existing(tx):
            found=set();ids=list({row['request_id'] for row in normalized})
            for offset in range(0,len(ids),100):
                batch=ids[offset:offset+100];args=[api_id,*batch]
                sql='SELECT id FROM autodoc_logs WHERE api_id='+tx.marker(0)+' AND id IN ('+', '.join(tx.marker(i) for i in range(1,len(args)))+');'
                found.update(row['id'] for row in tx.execute(sql,args,['Utf8']*len(args)))
            return found
        seen=repository.transaction(existing)
        for row in normalized:
            ident=row['request_id']
            if ident in seen:duplicates+=1
            else:valid.append({'method':row['method'],'path':row['path'],'status_code':row['status_code']})
            seen.add(ident)
        return respond(200,{'valid':len(valid),'skipped':duplicates,'invalid':len(errors),'errors':errors,'preview':valid[:5]})
    if action=='logs':
        if method=='GET':
            _,spec=load_spec(deps,project)
            from .activity import filters,log_page
            return respond(200,log_page(repository,project,spec,filters(query or 'size=100')))
        if method=='DELETE':
            from .activity import delete_logs
            return respond(200,delete_logs(repository,project,owner,body))
        if method=='POST':
            result=ingest(deps,api_id,[body]); return respond(400 if result['invalid'] else 200,result)
    if action=='logs/batch' and method=='POST': return respond(200,ingest(deps,api_id,body.get('logs') if isinstance(body,dict) else None))
    if action=='logs/import' and method=='POST':
        rows=import_rows(body);result={'imported':0,'skipped':0,'invalid':0,'errors':[]}
        if not rows:raise ValueError('Файл не содержит записей')
        for offset in range(0,len(rows),MAX_BATCH):
            batch=ingest(deps,api_id,rows[offset:offset+MAX_BATCH],source='import')
            for key in ('imported','skipped','invalid'):result[key]+=batch[key]
            result['errors'].extend({**e,'index':e['index']+offset} for e in batch['errors'])
        return respond(200,result)
    if action=='stats' and method=='GET':
        from .activity import filters,full_stats
        _,spec=load_spec(deps,project)
        doc=full_stats(repository,project,spec,filters(query))
        # Не передаём полные повторяющиеся схемы OpenAPI через API статистики.
        fields=('method','path','key','count','errors','avg_ms','error_pct','status_counts','has_example','summary','anchor')
        doc['endpoints']=[{key:row[key] for key in fields if key in row} for row in doc['endpoints']]
        for heavy in ('schemas','security_schemes','servers'):doc.pop(heavy,None)
        return respond(200,doc)
    raise APIError(405,'Метод не поддерживается')


def preview_route(method,deps,api_id):
    cfg,store,files,ai=deps
    action='document-preview'
    if action=='document-preview' and method=='GET':
        _,_,doc,_=analyze(deps,api_id)
        # Этот авторизованный предпросмотр не является публикацией или заданием ИИ.
        doc['platform_base_url']=cfg.platform_base_url.rstrip('/')
        for ep in doc['endpoints']:
            ep['examples']=[]
        html=render_html(doc,'OpenAPI',preview=True)
        if cfg.db_backend=='ydb' and len(html.encode('utf-8'))>300000:
            raise APIError(413,'Большая спецификация: доступен краткий предпросмотр методов')
        return {'statusCode':200,'headers':{'Content-Type':'text/html; charset=utf-8',
            'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"},
            'isBase64Encoded':False,'body':html}
    raise APIError(405,'Метод не поддерживается')


def generation_route(method,action,body,deps,repository,api_id,project):
    cfg,store,files,ai=deps
    if action=='generation/estimate' and method=='POST':
        from .generation_jobs import estimate
        return respond(200,estimate(deps,api_id,body))
    if action=='generate' and method=='POST':
        from .generation_jobs import start_job
        options={} if body is None else body
        if not isinstance(options,dict) or ('async' in options and type(options['async'])!=bool):raise ValueError('async должен быть boolean')
        # Облачные запросы должны быстро завершаться; закрытый обработчик выполняет каждый
        # вызов ИИ, даже для спецификации с одним методом.
        if cfg.db_backend=='ydb' or options.get('async') or project['endpoint_count']>8:
            return respond(202,start_job(deps,api_id,options))
        from .generation_jobs import synchronous
        return respond(200,synchronous(deps,api_id,options))
    if action=='runs' and method=='GET':
        from .generation_jobs import public_job
        return respond(200,{'runs':[public_job(row) for row in repository.list('runs',api_id,100)]})
    restore_match=re.fullmatch(r'runs/([a-zA-Z0-9-]{1,64})/restore',action or '')
    if restore_match and method=='POST':
        from .project_deletion import active
        from .project_access import settings_fingerprint
        from .accounts import require_active
        from .analyzer import utcnow
        ident=restore_match.group(1)
        def restore(tx):
            current=active(tx,api_id)
            if current.get('owner_id','legacy')!=project.get('owner_id','legacy'):raise APIError(404,'API недоступен')
            require_active(tx,current.get('owner_id','legacy'))
            if current.get('active_job_id') or current.get('generation_until',0)>time.time():raise APIError(409,'Завершите или отмените генерацию')
            run=tx.get('runs',api_id,ident)
            if not run or run.get('status')!='done' or not run.get('html_key') or not run.get('markdown_key'):raise APIError(404,'Документация недоступна')
            if run.get('spec_id')!=current.get('active_spec_id'):
                historical=tx.get('specs',api_id,run.get('spec_id'))
                latest=tx.get('specs',api_id,current.get('active_spec_id'))
                if not historical or not latest or (historical.get('sha256'),historical.get('source_url',''))!=(latest.get('sha256'),latest.get('source_url','')):raise APIError(409,'Сначала восстановите соответствующую версию OpenAPI')
            if run.get('settings_fingerprint')!=settings_fingerprint(current):raise APIError(409,'Настройки сохранения данных изменились. Создайте новую документацию')
            current.update(latest_run_id=ident,last_generated_at=utcnow())
            tx.put('apis',api_id,current)
            return {'run_id':ident,'version':run.get('version')}
        return respond(200,repository.transaction(restore))
    control_match=re.fullmatch(r'runs/([a-f0-9]{32})/(cancel|resume)',action or '')
    if control_match and method=='POST':
        from .generation_jobs import control
        job_id,operation=control_match.groups()
        if body is not None and not isinstance(body,dict):raise ValueError('Ожидается JSON-объект')
        return respond(200,control(deps,api_id,job_id,operation,body))
    if action and action.startswith('runs/') and method=='GET':
        ident=action.split('/')[1]
        if not re.fullmatch('[a-zA-Z0-9-]{1,64}',ident): raise APIError(400,'Некорректный run_id')
        run=repository.get('runs',api_id,ident)
        if not run: raise APIError(404,'Генерация не найдена')
        from .generation_jobs import public_job
        return respond(200,public_job(run))
    raise APIError(405,'Метод не поддерживается')

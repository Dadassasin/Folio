# Создаёт проекты и управляет версиями спецификаций OpenAPI.
"""Проверяем, сохраняем и загружаем неизменяемые спецификации проектов."""
from .dependencies import as_dependencies
import hashlib
import json
import secrets
import time
import uuid
from .analyzer import parse_spec, utcnow
from .project_access import APIError, repo, digest, require_id, get_project, require_owner, project_view

def spec_input(body, *, include_portable=False):
    if not isinstance(body,dict): raise ValueError('Ожидается JSON-объект')
    if isinstance(body.get('yaml'),str): raw=body['yaml'].encode()
    elif isinstance(body.get('spec'),dict): raw=json.dumps(body['spec'],ensure_ascii=False,allow_nan=False).encode()
    else: raise ValueError('Загрузите YAML/JSON в поле yaml или spec')
    source=text_field(body,'source_url',limit=2048)
    if body.get('related_files') is not None and body['related_files']!={}:
        from .openapi_import import load_document,bundle_documents
        root=load_document(raw)
        if not isinstance(root,dict):raise ValueError('OpenAPI должен быть объектом')
        root=bundle_documents(root,body['related_files'],source,body.get('root_path',''))
        raw=json.dumps(root,ensure_ascii=False,allow_nan=False).encode()
    from .portable_openapi import split_portable
    raw,portable=split_portable(raw,source)
    if portable:source=portable.get('source-url') or source
    spec=parse_spec(raw,source)
    strict=body.get('strict_validation',False)
    if type(strict)!=bool:raise ValueError('strict_validation: boolean')
    if strict and spec['compatibility']['validation']['status']!='valid':
        v=spec['compatibility']['validation'];raise ValueError('Строгая проверка: '+('; '.join(e['path']+': '+e['message'] for e in v['errors']) or '; '.join(v['notes']) or 'Проверка не завершена'))
    return (raw,spec,portable) if include_portable else (raw,spec)


def text_field(body,key,default='',limit=200):
    value=body.get(key,default)
    if not isinstance(value,str) or len(value)>limit: raise ValueError(f'{key}: строка до {limit} символов')
    return value.strip()


def validate_settings(body, previous=None):
    base=text_field(body,'base_url',(previous or {}).get('base_url',''),2048)
    if base:
        from .contract import valid_base
        if not valid_base(base):
            raise ValueError('base_url: HTTP(S) URL без пароля, query и fragment')
    capture=body.get('capture_bodies',(previous or {}).get('capture_bodies',False))
    fields=body.get('body_fields',(previous or {}).get('body_fields',[]))
    if type(capture)!=bool or not isinstance(fields,list) or len(fields)>50 or any(not isinstance(x,str) or not 1<=len(x)<=100 for x in fields):
        raise ValueError('capture_bodies: boolean; body_fields: до 50 имён полей')
    return {'base_url':base,'capture_bodies':capture,'body_fields':fields}


def create_project(deps,body,api_id=None,owner_id="legacy"):
    cfg,store,files,ai=deps
    repository=repo(store)
    raw,spec,portable=spec_input(body,include_portable=True)
    from .secret_guard import credentials, reject
    from .openapi_import import load_document
    protected=credentials(cfg);reject(body,protected);reject(raw,protected);reject(spec,protected);reject(load_document(raw),protected)
    api_id=api_id or uuid.uuid4().hex
    require_id(api_id)
    if repository.get('apis',api_id): raise APIError(409,'API с таким идентификатором уже существует')
    spec_id=uuid.uuid4().hex
    key=f'apis/{api_id}/openapi/versions/{spec_id}.yaml'
    deferred=body.get('defer_key',False)
    if type(deferred)!=bool:raise ValueError('defer_key: boolean')
    token=None if deferred else secrets.token_urlsafe(32)
    project={'api_id':api_id,'owner_id':owner_id,'name':text_field(body,'name',spec['title']) or spec['title'],
             'description':text_field(body,'description',spec['description'],2000),
             'author':text_field(body,'author','Не указан'),'created_at':utcnow(),'updated_at':utcnow(),
             'status':'active','active_spec_id':spec_id,'latest_run_id':None,'generation_state':'never',
             'version':spec['version'],'endpoint_count':len(spec['endpoints']), 'log_count':0,
             'ingest_hash':digest(token) if token else '',**validate_settings(body)}
    if not project['base_url']:
        project['base_url']=spec['server_inventory']['recommended_url']
    metadata={'spec_id':spec_id,'version':spec['version'],'author':project['author'],
              'created_at':project['created_at'],'source_url':spec['source_url'],'object_key':key,'sha256':hashlib.sha256(raw).hexdigest()}
    written=[]; imported=None
    def save(tx):
        from .accounts import require_active
        require_active(tx,owner_id)
        if tx.get('apis',api_id): raise APIError(409,'API с таким идентификатором уже существует')
        from .security_limits import check_project_limit
        check_project_limit(tx,cfg,owner_id)
        tx.put('specs',api_id,metadata,spec_id)
        if imported:tx.put('runs',api_id,imported,imported['run_id'])
        tx.put('apis',api_id,project)
    try:
        written.append(key);files.put(key,raw,'application/yaml; charset=utf-8')
        if portable:
            from .portable_openapi import prepare_import
            imported=prepare_import(cfg,files,project,metadata,spec,portable,written)
            project.update(latest_run_id=imported['run_id'],last_generated_at=imported['finished_at'],generation_state='done')
        repository.transaction(save)
    except Exception:
        # Заблокированный аккаунт или неудачная вставка не должны оставлять новый объект без владельца.
        if not repository.get('apis',api_id):
            for object_key in written:files.delete(object_key)
        raise
    return {**project_view(repository,project),**({'ingest_key':token} if token else {}),**({'documentation_imported':True} if imported else {})}


def update_spec(deps,api_id,body,owner_id=None):
    deps = as_dependencies(deps)
    repository=repo(deps.store)
    project=get_project(repository,api_id)
    if owner_id is not None:require_owner(project,owner_id)
    if project.get('active_job_id') or project.get('generation_until',0)>time.time():raise APIError(409,'Дождитесь окончания генерации или отмените задачу')
    if body.get('expected_spec_id') and body['expected_spec_id']!=project['active_spec_id']:raise APIError(409,'Спецификация изменилась в другой сессии. Повторите сравнение.')
    raw,spec,portable=spec_input(body,include_portable=True)
    from .secret_guard import credentials, reject
    from .openapi_import import load_document
    protected=credentials(deps.config);reject(body,protected);reject(raw,protected);reject(spec,protected);reject(load_document(raw),protected)
    spec_id=uuid.uuid4().hex
    key=f'apis/{api_id}/openapi/versions/{spec_id}.yaml'
    from .project_deletion import active
    metadata={'spec_id':spec_id,'version':spec['version'],'author':text_field(body,'author',project['author']),
              'created_at':utcnow(),'source_url':spec['source_url'],'object_key':key,'sha256':hashlib.sha256(raw).hexdigest()}
    imported=None;written=[key]
    def save(tx):
        current=active(tx,api_id)
        if owner_id is not None:
            require_owner(current,owner_id)
            from .accounts import require_active
            require_active(tx,owner_id)
        if current.get('active_job_id') or current.get('generation_until',0)>time.time(): raise APIError(409,'Дождитесь окончания генерации или отмените задачу')
        if current.get('status')!='active': raise APIError(409,'Проект архивирован')
        if body.get('expected_spec_id') and body['expected_spec_id']!=current['active_spec_id']:raise APIError(409,'Спецификация изменилась в другой сессии. Повторите сравнение.')
        current.update(active_spec_id=spec_id,version=spec['version'],endpoint_count=len(spec['endpoints']),updated_at=utcnow())
        tx.put('specs',api_id,metadata,spec_id)
        if imported:
            current.update(latest_run_id=imported['run_id'],last_generated_at=imported['finished_at'],generation_state='done')
            tx.clear('stats',api_id)
            tx.put('runs',api_id,imported,imported['run_id'])
        tx.put('apis',api_id,current)
    # Проверяем метаданные перед записью; однозначный отказ транзакции не оставляет бесхозный объект.
    from .project_deletion import object_writer, discard_uncommitted
    with object_writer(deps,api_id):
        try:
            deps.artifacts.put(key,raw,'application/yaml; charset=utf-8')
            if portable:
                from .portable_openapi import prepare_import
                imported=prepare_import(deps.config,deps.artifacts,project,metadata,spec,portable,written)
            repository.transaction(save)
        except (APIError,ValueError):
            for object_key in written:discard_uncommitted(deps,object_key)
            raise
    return {**metadata,**({'documentation_imported':True} if imported else {})}


def load_spec(deps,project):
    deps = as_dependencies(deps)
    metadata=repo(deps.store).get('specs',project['api_id'],project['active_spec_id'])
    if not metadata: raise APIError(409,'Активная спецификация отсутствует; выполните миграцию')
    raw=deps.artifacts.get(metadata['object_key'])
    return metadata,parse_spec(raw,metadata.get('source_url',''),include_contract=True)

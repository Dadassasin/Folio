# Проверяет идентификаторы, принадлежность проектов и разрешения.
"""Идентификация проекта, проверка доступа и точка входа репозитория."""
import hashlib
import json
import re
import time
from .project_store import ProjectStore

DEMO="products-demo"
ID=re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")

class APIError(Exception):
    def __init__(self,status,message): self.status,self.message=status,message


def repo(store):
    if not hasattr(store,'_projects'): store._projects=ProjectStore(store)
    return store._projects


def digest(value): return hashlib.sha256(value.encode()).hexdigest()


def public(project):
    result={k:v for k,v in project.items() if k not in ('ingest_hash','generation_token','generation_until','owner_id','share_token') and not k.startswith('_')}
    if not project.get('active_job_id') and project.get('generation_state')=='running' and project.get('generation_until',0)<time.time():
        result['generation_state']='failed'
        result['generation_notice']='Истёк срок выполнения; предыдущий результат сохранён. Повторите генерацию.'
    result['key_configured']=bool(project.get('ingest_hash'))
    return result


def settings_fingerprint(project):
    return digest(json.dumps({**{k:project.get(k) for k in ('name','base_url','capture_bodies','body_fields')},**({'logs_revision':project['logs_revision']} if project.get('logs_revision') else {})},sort_keys=True,ensure_ascii=False))


def project_view(repository,project):
    result=public(project)
    run=repository.get('runs',project['api_id'],project['latest_run_id']) if project.get('latest_run_id') else None
    result['published']=({'run_id':run['run_id'],'version':run.get('version','Не указана'),
        'spec_id':run.get('spec_id'),'created_at':run.get('finished_at',run.get('created_at')),
        'ai_mode':run.get('ai_mode','off'),'methods':run.get('total',run.get('endpoints'))} if run else None)
    same_spec=bool(run and run.get('spec_id')==project.get('active_spec_id'))
    if run and not same_spec:
        previous=repository.get('specs',project['api_id'],run.get('spec_id'))
        current=repository.get('specs',project['api_id'],project.get('active_spec_id'))
        same_spec=bool(previous and current and (previous.get('sha256'),previous.get('source_url',''))==(current.get('sha256'),current.get('source_url','')))
    stale=bool(run and (not same_spec or
        (run.get('settings_fingerprint') and run['settings_fingerprint']!=settings_fingerprint(project)) or
        (run.get('kind')=='imported_documentation' and project.get('log_count',0)>0)))
    result['documentation_state']='missing' if not run else 'stale' if stale else 'current'
    result['new_logs']=max(0,project.get('log_count',0)-run.get('sample_log_count',project.get('log_count',0))) if run else project.get('log_count',0)
    return result


def require_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value): raise APIError(400,'Некорректный api_id')
    return value


def get_project(repository,api_id,archived=False):
    require_id(api_id)
    project=repository.get('apis',api_id)
    if not project or project.get('status')=='deleted' or (project.get('status')!='active' and not (archived and project.get('status')=='archived')): raise APIError(404,'API не найден или недоступен')
    return project


def all_projects(repository):
    after=''
    while True:
        rows=repository.transaction(lambda tx:tx.page('apis',after=after))
        if not rows:return
        for row in rows:yield json.loads(row['payload'])
        after=rows[-1]['ident']


def owns(project,owner):
    return project.get('owner_id','legacy')==owner


def require_owner(project,owner):
    if not owns(project,owner):raise APIError(404,'API не найден или недоступен')
    return project

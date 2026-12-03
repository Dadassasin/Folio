# Переносит данные в новую структуру с проверкой результата.
"""Явная миграция с расширением, копированием и проверкой; старые таблицы и объекты не удаляются."""
import json
from pathlib import Path
from .project_access import repo, DEMO
from .project_specs import create_project


def migrate(deps,apply=False):
    cfg,legacy,files,ai=deps
    tables={name:legacy._read(f'SELECT * FROM {name}') if hasattr(legacy,'_read') else legacy._run(f'SELECT * FROM {name};')
            for name in ('request_logs','api_specs','documentation_runs','endpoint_stats')}
    report={'mode':'apply' if apply else 'dry-run','source':{name:len(rows) for name,rows in tables.items()},
            'target_api':DEMO,'legacy_data_retained':True}
    if not apply: return report
    repository=repo(legacy); repository.initialize()
    if not repository.get('apis',DEMO):
        raw=files.get('openapi/products.yaml').decode()
        latest_spec=max(tables['api_specs'],key=lambda row:row.get('created_at',''),default={})
        create_project(deps,{'yaml':raw,'author':latest_spec.get('author','Миграция существующих данных'),
                            'capture_bodies':True,'body_fields':['id','name','price','error']},DEMO)
    project=repository.get('apis',DEMO)
    if project.get('status')!='active':
        return {**report,'status':'skipped','reason':'Проект удалён или недоступен; исходные legacy-данные не изменены'}
    # Копируем неизменяемые исторические метаданные без замены активных указателей пользователя.
    for row in tables['api_specs']:
        ident='legacy-'+str(row['spec_id'])
        if not repository.get('specs',DEMO,ident):
            repository.transaction(lambda tx,r=row,i=ident: tx.put('specs',DEMO,{**r,'spec_id':i,'legacy':True},i))
    for row in tables['documentation_runs']:
        ident='legacy-'+str(row['run_id'])
        if not repository.get('runs',DEMO,ident):
            repository.transaction(lambda tx,r=row,i=ident: tx.put('runs',DEMO,{**r,'run_id':i,'legacy':True,
                'status':r.get('status','done'),'html_key':r['object_key'],'spec_id':None},i))
    def copy_logs(tx):
        current=tx.get('apis',DEMO); inserted=0
        for row in tables['request_logs']:
            if not tx.get('logs',DEMO,row['request_id']):
                tx.put('logs',DEMO,{**row,'path':row['route'],'documented':True},row['request_id']); inserted+=1
        current['log_count']=current.get('log_count',0)+inserted
        tx.put('apis',DEMO,current)
        return inserted
    report['new_logs']=repository.transaction(copy_logs)
    if not project.get('latest_run_id'):
        try:
            html=files.get('generated/latest.html'); md=files.get('generated/latest.md')
        except (FileNotFoundError,KeyError): html=md=None
        if html is not None:
            prefix=f'apis/{DEMO}/runs/migration-latest/'
            files.put(prefix+'documentation.html',html,'text/html; charset=utf-8')
            files.put(prefix+'documentation.md',md,'text/markdown; charset=utf-8')
            result={'run_id':'migration-latest','spec_id':project['active_spec_id'],'legacy':True,'status':'done',
                    'html_key':prefix+'documentation.html','markdown_key':prefix+'documentation.md',
                    'created_at':project['created_at'],'ai_mode':'legacy-unverified'}
            def publish(tx):
                current=tx.get('apis',DEMO)
                if not current.get('latest_run_id'):
                    tx.put('runs',DEMO,result,'migration-latest')
                    current.update(latest_run_id='migration-latest',generation_state='ready')
                    tx.put('apis',DEMO,current)
            repository.transaction(publish)
    # Сохраняем и старую статистику; она остаётся исторической до следующей генерации.
    def stats(tx):
        if tx.list('stats',DEMO,1): return
        for row in tables['endpoint_stats']:
            ep={'key':row['endpoint_key'],'method':row['method'],'path':row['route'],'count':row['calls'],
                'errors':row['errors'],'avg_ms':row['avg_duration_ms'],'has_example':bool(row['has_example'])}
            tx.put('stats',DEMO,ep,ep['key'])
    repository.transaction(stats)
    def verify(tx):
        return sum(tx.get('logs',DEMO,row['request_id']) is not None for row in tables['request_logs'])
    report['verified_legacy_logs']=repository.transaction(verify)
    if report['verified_legacy_logs']!=len(tables['request_logs']): raise RuntimeError('Migration verification failed')
    report['status']='verified'
    return report

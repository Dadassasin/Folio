# Предоставляет доверенные служебные команды управления аккаунтами.
"""CLI доверенного оператора. Не предоставляется как HTTP-панель администратора."""
from .dependencies import as_dependencies
import argparse
import json
import time
from .accounts import account, audit, OWNER
from .project_access import repo, all_projects, APIError


def records(repository, namespace):
    after=''
    while True:
        page=repository.transaction(lambda tx:tx.page('auth',namespace,after))
        if not page:return
        for item in page:yield item['ident'],json.loads(item['payload'])
        after=page[-1]['ident']


def change_account(deps, owner, action):
    deps = as_dependencies(deps)
    if not isinstance(owner,str) or not OWNER.fullmatch(owner):raise ValueError('Укажите owner_id аккаунта Яндекс ID')
    repository=repo(deps.store)
    def update(tx):
        row=account(tx,owner)
        if not row:raise ValueError('Аккаунт не найден')
        if row['status'] in ('deleting','deleted'):raise ValueError('Аккаунт удаляется или удалён')
        if action=='block':row['status']='blocked'
        elif action=='unblock':row['status']='active'
        elif action!='revoke':raise ValueError('Неизвестное действие')
        row['epoch']+=1
        tx.put('auth','accounts',row,owner);audit(tx,action,owner)
        return {'owner_id':owner,'status':row['status']}
    return repository.transaction(update)


def delete_account(deps, owner, apply=False):
    """Сначала помечаем удаление; повторы безопасны. Активные задания останавливаются до удаления."""
    deps = as_dependencies(deps)
    from .project_deletion import delete_project
    if not isinstance(owner,str) or not OWNER.fullmatch(owner):raise ValueError('Удаление служебного рабочего пространства запрещено')
    repository=repo(deps.store)
    user=repository.transaction(lambda tx:account(tx,owner))
    if not user:raise ValueError('Аккаунт не найден')
    if user['status']=='deleted':return {'owner_id':owner,'status':'deleted'}
    def projects():
        return [p for p in all_projects(repository) if p.get('owner_id')==owner and p.get('status')!='deleted']
    def busy(p):return bool(p.get('active_job_id') or p.get('generation_until',0)>time.time() or any(v>time.time() for v in p.get('_writers',{}).values()))
    selected=projects()
    if not apply:return {'owner_id':owner,'status':user['status'],'projects':[{'api_id':p['api_id'],'name':p.get('name'),'busy':busy(p)} for p in selected],'mode':'dry-run'}
    if any(busy(p) for p in selected):raise ValueError('Сначала завершите или отмените активные операции. Удаление не начато.')
    def mark(tx):
        row=account(tx,owner)
        if not row or row['status']=='deleted':raise ValueError('Аккаунт не найден или удалён')
        row.update(status='deleting',epoch=row['epoch']+1);tx.put('auth','accounts',row,owner);audit(tx,'delete-start',owner)
    repository.transaction(mark)
    for p in projects():delete_project(deps,p['api_id'],p['name'],owner_id=owner)
    for ident,row in records(repository,'sessions'):
        if row['owner_id']==owner:repository.transaction(lambda tx:tx.remove('auth','sessions',ident))
    def finish(tx):
        row=account(tx,owner)
        tx.put('auth','accounts',{'owner_id':owner,'status':'deleted','epoch':row['epoch'],'deleted_at':int(time.time())},owner)
        audit(tx,'delete-finish',owner)
    repository.transaction(finish)
    return {'owner_id':owner,'status':'deleted','projects_removed':len(selected)}


def cleanup(deps):
    deps = as_dependencies(deps)
    repository=repo(deps.store);now=int(time.time());counts={}
    for namespace in ('sessions','oauth','limits'):
        count=0
        for ident,_ in records(repository,namespace):
            def remove(tx):
                row=tx.get('auth',namespace,ident)
                if not row:return False
                if namespace=='sessions':
                    user=account(tx,row['owner_id'])
                    expired=min(row['expires_at'],row['absolute_at'])<=now or not user or user['epoch']!=row['epoch'] or user['status']!='active'
                else:expired=row.get('expires_at',row.get('until',0))<=now
                if expired:tx.remove('auth',namespace,ident)
                return expired
            count+=bool(repository.transaction(remove))
        counts[namespace]=count
    return counts


def main():
    from .service import dependencies
    parser=argparse.ArgumentParser(description='Управление Folio с доверенного сервера')
    parser.add_argument('action',choices=['accounts','block','unblock','revoke','delete','cleanup','audit','status','reset-login-limit','cancel-jobs'])
    parser.add_argument('--owner');parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();deps=dependencies();repository=repo(deps.store)
    try:
        if args.action=='accounts':result=[{k:r[k] for k in ('owner_id','status','created_at','last_login_at') if k in r} for _,r in records(repository,'accounts')]
        elif args.action=='audit':result=[r for _,r in records(repository,'audit')]
        elif args.action=='status':
            from collections import Counter
            result={'accounts':dict(Counter(r['status'] for _,r in records(repository,'accounts'))),'projects':dict(Counter(p['status'] for p in all_projects(repository))),'migrations':[r['version'] for _,r in records(repository,'migrations')]}
        elif args.action=='cleanup':result=cleanup(deps)
        elif args.action=='reset-login-limit':
            repository.transaction(lambda tx:(tx.remove('auth','limits','access-code'),audit(tx,'reset-login-limit','legacy')));result={'ok':True}
        elif not args.owner:raise ValueError('Укажите --owner')
        elif args.action=='delete':result=delete_account(deps,args.owner,args.apply)
        elif args.action=='cancel-jobs':
            if not OWNER.fullmatch(args.owner):raise ValueError('Укажите owner_id аккаунта Яндекс ID')
            from .generation_jobs import control
            result=[]
            for project in all_projects(repository):
                if project.get('owner_id')==args.owner and project.get('active_job_id'):
                    job=control(deps,project['api_id'],project['active_job_id'],'cancel')
                    result.append({'api_id':project['api_id'],'status':job['status']})
            repository.transaction(lambda tx:audit(tx,'cancel-jobs',args.owner))
        else:result=change_account(deps,args.owner,args.action)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError,APIError) as exc:parser.exit(1,str(getattr(exc,'message',exc))+'\n')

if __name__=='__main__':main()

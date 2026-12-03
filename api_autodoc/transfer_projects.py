# Предоставляет служебный перенос проектов между владельцами.
"""Явный автономный перенос выбранных старых проектов владельцу Яндекс ID."""
import argparse
import json
import re
import time
from .project_access import repo, APIError, DEMO


def transfer(deps, owner, api_ids, apply=False):
    cfg, store, _, _ = deps
    if cfg.db_backend!='sqlite' or cfg.storage_backend!='local':
        raise ValueError('Перенос поддерживается только для локальной SQLite и файлов. Остановите Folio перед переносом.')
    if not cfg.yandex_id_enabled:
        raise ValueError('Сначала подключите Яндекс ID')
    if not re.fullmatch(r'yandex-[a-f0-9]{64}',owner):raise ValueError('Неверный owner_id из /api/session')
    api_ids=list(dict.fromkeys(api_ids))
    if not api_ids:raise ValueError('Выберите хотя бы один проект')
    def operation(tx):
        from .accounts import account,require_active
        if not account(tx,owner):raise ValueError('Сначала войдите в целевой аккаунт')
        require_active(tx,owner)
        selected=[]
        for ident in api_ids:
            if ident==DEMO:raise ValueError('Служебный демонстрационный API переносить нельзя')
            project=tx.get('apis',ident)
            if not project or project.get('status')!='active' or project.get('owner_id','legacy')!='legacy':
                raise ValueError(f'Проект {ident} не найден, неактивен или уже принадлежит другому владельцу')
            if project.get('active_job_id') or project.get('generation_until',0)>time.time() or any(v>time.time() for v in project.get('_writers',{}).values()):
                raise ValueError(f'Завершите активную генерацию или запись в проекте {ident}')
            selected.append(project)
        if apply:
            for project in selected:
                project['owner_id']=owner
                tx.put('apis',project['api_id'],project)
        return {'mode':'apply' if apply else 'dry-run','projects':[{'api_id':p['api_id'],'name':p['name']} for p in selected]}
    return repo(store).transaction(operation)


def main():
    from .service import dependencies
    parser=argparse.ArgumentParser(description='Остановите Folio. Перенос выбранных локальных API из входа по коду в аккаунт Яндекс ID.')
    parser.add_argument('--owner',required=True,help='owner_id из /api/session после входа через Яндекс ID')
    parser.add_argument('--api-id',required=True,action='append',help='ID проекта, можно повторить параметр')
    parser.add_argument('--apply',action='store_true',help='Применить перенос; без флага только проверка')
    args=parser.parse_args()
    try:print(json.dumps(transfer(dependencies(),args.owner,args.api_id,args.apply),ensure_ascii=False,indent=2))
    except (ValueError,APIError) as exc:parser.exit(1,str(exc)+'\n')

if __name__=='__main__':main()

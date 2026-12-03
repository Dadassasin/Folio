# Контролирует ограничения проектов, журналов, токенов и частоты запросов.
"""Небольшие серверные лимиты ресурсов для контролируемого учебного развёртывания."""
from datetime import datetime, timezone
import json


def check_project_limit(tx,cfg,owner):
    limit=cfg.max_projects_per_account
    if not limit:return
    after='';count=0
    while True:
        rows=tx.page('apis',after=after)
        if not rows:return
        for row in rows:
            p=json.loads(row['payload'])
            if p.get('owner_id','legacy')==owner and p.get('status')!='deleted':count+=1
        if count>=limit:
            from .project_access import APIError
            raise APIError(429,'Достигнут лимит проектов. Удалите ненужный API.')
        after=rows[-1]['ident']


def reserve_ai(tx,cfg,owner,charge):
    """Резервируем консервативный объём перед обращениями к провайдеру, включая повторы.

    Возврат резерва не выполняется (даже при неотправленных вызовах), что ограничивает число
    попыток. Одна строка на владельца перезаписывается при смене суток UTC.
    Существующая сериализуемая транзакция проекта защищает параллельные вызовы.
    """
    day=datetime.now(timezone.utc).date().isoformat()
    updates=[]
    for identity,limit in ((owner,cfg.max_daily_ai_tokens),('__global__',cfg.max_global_daily_ai_tokens)):
        if not limit:continue
        row=tx.get('auth','ai-quota',identity) or {}
        used=row.get('reserved',0) if row.get('day')==day else 0
        if used+charge>limit:return False
        updates.append((identity,used+charge))
    for identity,used in updates:
        tx.put('auth','ai-quota',{'day':day,'reserved':used},identity)
    return True


def allow_proxy(tx,cfg,api_id):
    """Фиксированный минутный лимит; расход учитывается до обращения к исходному API."""
    import time
    limit=cfg.proxy_requests_per_minute
    if not limit:return True
    minute=int(time.time())//60
    row=tx.get('auth','proxy-rate',api_id) or {}
    used=row.get('count',0) if row.get('minute')==minute else 0
    if used>=limit:return False
    tx.put('auth','proxy-rate',{'minute':minute,'count':used+1},api_id)
    return True

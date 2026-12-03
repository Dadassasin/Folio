# Фильтрует журнал и рассчитывает статистику обращений и процентили задержек.
"""Запросы к журналу в пределах проекта. Без глобальной статистики аккаунтов.

Используем условия БД по дате, статусу и методу, а также ограниченный обход по первичному ключу.
Для сортировки и агрегации сохраняются только метаданные; тела загружаются для страницы.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import ceil, isfinite
from urllib.parse import parse_qs
import json
from .ingestion import METHODS, match_route
from .analyzer import calculate


def filters(query):
    raw=parse_qs(query,keep_blank_values=True,max_num_fields=20)
    def val(key,default=''):
        values=raw.get(key,[default])
        if len(values)!=1:raise ValueError('Повторяющийся параметр фильтра')
        return values[0]
    def date(key):
        v=val(key)
        if not v:return ''
        try:
            d=datetime.fromisoformat(v.replace('Z','+00:00'))
            if d.tzinfo is None:raise ValueError()
            return d.astimezone(timezone.utc).isoformat(timespec='microseconds')
        except ValueError:raise ValueError('Укажите дату с часовым поясом') from None
    start,end=date('from'),date('to')
    if start and end and start>end:raise ValueError('Начало периода позже окончания')
    method,status,sort=val('method'),val('status'),val('sort','new')
    if method and method not in METHODS:raise ValueError('Неизвестный метод')
    if status and status not in ('1','2','3','4','5') and not (status.isascii() and status.isdigit() and 100<=int(status)<=599):raise ValueError('Некорректный статус')
    if sort not in ('new','old','slow','status'):raise ValueError('Некорректная сортировка')
    try:
        page=int(val('page','1'));size=int(val('size','25'));min_ms=float(val('min_ms','0') or 0)
    except ValueError:raise ValueError('Некорректный номер страницы или длительность') from None
    metadata=val('metadata')=='1'
    if not 1<=page<=1000000 or not 1<=size<=(500 if metadata else 100) or not isfinite(min_ms) or not 0<=min_ms<=3600000:raise ValueError('Некорректные границы фильтра')
    q=val('q').strip().casefold()
    if len(q)>256:raise ValueError('Поиск: до 256 символов')
    source=val('source')
    if source not in ('','proxy','direct','import','unknown'):raise ValueError('Неизвестный источник')
    return dict(start=start,end=end,method=method,status=status,sort=sort,page=page,size=size,q=q,min_ms=min_ms,source=source,metadata=metadata)


# Фильтрация и выбор метаданных в одном месте для пагинации и агрегации.
_SQLITE_COLUMNS = "id,created_at,method,route,status_code,duration_ms, json_extract(payload,'$.path') AS path,json_extract(payload,'$.source') AS source,json_extract(payload,'$.proxy_error') AS proxy_error,json_extract(payload,'$.contract_check') AS contract_check"
_CLOUD_COLUMNS = 'id,created_at,method,route,status_code,duration_ms,payload'


def journal_where(tx, api_id, f, after=None):
    args=[api_id];types=['Utf8'];where=['api_id='+tx.marker(0)]
    def add(column,op,value,typ):
        where.append(column+op+tx.marker(len(args)));args.append(value);types.append(typ)
    if after is not None:add('id','>',after,'Utf8')
    if f['start']:add('created_at','>=',f['start'],'Utf8')
    if f['end']:add('created_at','<=',f['end'],'Utf8')
    if f['method']:add('method','=',f['method'],'Utf8')
    if f['status']:
        n=int(f['status'])
        if len(f['status'])==1:add('status_code','>=',n*100,'Int64');add('status_code','<',(n+1)*100,'Int64')
        else:add('status_code','=',n,'Int64')
    if f['min_ms']:add('duration_ms','>=',f['min_ms'],'Double')
    return ' AND '.join(where),args,types


def metadata_row(row):
    if 'payload' in row:
        p=json.loads(row.pop('payload'));row.update(path=p.get('path'),source=p.get('source'),proxy_error=p.get('proxy_error'),contract_check=p.get('contract_check'))
    elif isinstance(row.get('contract_check'),str):row['contract_check']=json.loads(row['contract_check'])
    row['path']=row.get('path') or row['route'];row['source']=row.get('source') or 'unknown';row['request_id']=row.pop('id')
    return row


def scan(tx,api_id,f):
    """Ограниченные порции без неявного общего предела. Стабильный обход по первичному ключу."""
    after=''
    while True:
        where,args,types=journal_where(tx,api_id,f,after)
        columns=_SQLITE_COLUMNS if tx.repo.sqlite else _CLOUD_COLUMNS
        rows=tx.execute('SELECT '+columns+' FROM autodoc_logs WHERE '+where+' ORDER BY id LIMIT 500;',args,types)
        if not rows:break
        for row in rows:
            r=metadata_row(row)
            if f['source'] and r['source']!=f['source']:continue
            if f['q'] and f['q'] not in (r['path']+' '+r['route']+' '+r['request_id']).casefold():continue
            yield r
        after=rows[-1]['request_id']


def sqlite_page(tx, api_id, f):
    """Подсчёт и пагинация в SQL; не загружаем весь журнал для обычных фильтров."""
    where,args,types=journal_where(tx,api_id,f)
    if f['source']:
        where+=" AND COALESCE(NULLIF(json_extract(payload,'$.source'),''),'unknown')="+tx.marker(len(args))
        args.append(f['source']);types.append('Utf8')
    total=tx.execute('SELECT COUNT(*) AS total FROM autodoc_logs WHERE '+where+';',args,types)[0]['total']
    pages=max(1,ceil(total/f['size']));page=min(f['page'],pages)
    order={'new':'created_at DESC,id DESC','old':'created_at ASC,id ASC','slow':'duration_ms DESC,created_at DESC,id DESC','status':'status_code ASC,created_at DESC,id DESC'}[f['sort']]
    # Лимит и смещение вычисляются из проверенных целых значений страницы и размера.
    rows=tx.execute(f'SELECT {_SQLITE_COLUMNS} FROM autodoc_logs WHERE {where} ORDER BY {order} LIMIT {f["size"]} OFFSET {(page-1)*f["size"]};',args,types)
    return [metadata_row(row) for row in rows],total,page,pages


def ordered(rows,sort):
    rows.sort(key=lambda r:(r['created_at'],r['request_id']),reverse=sort!='old')
    if sort=='slow':rows.sort(key=lambda r:r['duration_ms'],reverse=True)
    if sort=='status':rows.sort(key=lambda r:r['status_code'])
    return rows


def checked_project(tx,project):
    from .project_access import require_owner, APIError
    from .project_deletion import active
    from .accounts import require_active
    current=active(tx,project['api_id'])
    require_owner(current,project.get('owner_id','legacy'))
    require_active(tx,current.get('owner_id','legacy'))
    if current['active_spec_id']!=project['active_spec_id'] or current.get('base_url')!=project.get('base_url'):
        raise APIError(409,'Спецификация изменилась. Обновите страницу')
    return current


def log_page(repository,project,spec,f):
    from .project_logs import sanitize_rows
    def read(tx):
        current=checked_project(tx,project)
        if tx.repo.sqlite and not f['q']:
            selected,total,page,pages=sqlite_page(tx,project['api_id'],f)
        else:
            rows=ordered(list(scan(tx,project['api_id'],f)),f['sort'])
            total=len(rows);pages=max(1,ceil(total/f['size']));page=min(f['page'],pages)
            selected=rows[(page-1)*f['size']:page*f['size']]
        if not f['metadata']:
            selected=sanitize_rows([tx.get('logs',project['api_id'],r['request_id']) for r in selected],current,spec)
        return {'logs':selected,'total':total,'page':page,'pages':pages,'limit':f['size'],'journal_revision':current.get('journal_revision',0)}
    return repository.transaction(read, read_only=True)


def timeline(rows, start_filter="", end_filter=""):
    points=[]
    for r in rows:
        try: points.append((int(datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).timestamp()), int(r['status_code'])>=400))
        except (ValueError,TypeError,KeyError,OverflowError):continue
    if not points:return {'step_seconds':300,'buckets':[]}
    lo=min(t for t,_ in points);hi=max(t for t,_ in points)
    if start_filter:lo=min(lo,int(datetime.fromisoformat(start_filter).timestamp()))
    if end_filter:hi=max(hi,int(datetime.fromisoformat(end_filter).timestamp()))
    span=hi-lo
    step=next((x for x in (60,300,900,3600,10800,86400,604800,2592000) if span/x<=36), max(2592000,ceil(span/36/86400)*86400))
    start=lo//step*step;end=hi//step*step
    # Учитываем контекст и пропуски даже при одном коротком всплеске.
    if not start_filter:start=min(start,end-5*step)
    counts=defaultdict(lambda:[0,0])
    for t,error in points:
        value=counts[t//step*step];value[0]+=1;value[1]+=error
    return {'step_seconds':step,'buckets':[{'at':t,'calls':counts[t][0],'errors':counts[t][1]} for t in range(start,end+step,step)]}


def full_stats(repository,project,spec,f):
    """Точные количества и задержки по всем подходящим строкам, независимо от выборки ИИ."""
    def read(tx):
        current=checked_project(tx,project)
        return list(scan(tx,project['api_id'],f)),current.get('log_count',0)
    rows,stored=repository.transaction(read, read_only=True)
    doc=calculate(spec,[]); ep={(x['method'],x['path']):x for x in doc['endpoints']}
    statuses=Counter(); methods=Counter(); days=defaultdict(lambda:[0,0,0.]); unknown=[];unknown_count=0;proxy_errors=0
    durations=[];errors=0
    for r in rows:
        status=int(r['status_code']);ms=float(r['duration_ms']);err=int(status>=400)
        errors+=err;durations.append(ms);statuses[str(status)]+=1;methods[r['method']]+=1
        day=days[r['created_at'][:10]];day[0]+=1;day[1]+=err;day[2]+=ms
        proxy_errors+=bool(r.get('proxy_error'))
        matched=match_route(r['method'],r['path'],spec,project.get('base_url',''))
        x=ep.get((r['method'],matched))
        if x is None:
            unknown_count+=1
            if len(unknown)<100:unknown.append(dict(method=r['method'],path=r['path'],status=status))
            continue
        x['count']+=1;x['errors']+=err;x['avg_ms']+=ms;x['status_counts'][str(status)]=x['status_counts'].get(str(status),0)+1;x['has_example']=True
    for x in ep.values():
        if x['count']:
            x['avg_ms']=round(x['avg_ms']/x['count'],2);x['error_pct']=round(x['errors']*100/x['count'],1)
    n=len(rows);durations.sort()
    def percentile(p):return round(durations[max(0,ceil(n*p)-1)],2) if n else None
    covered=sum(x['has_example'] for x in ep.values());doc.update(total_requests=sum(x['count'] for x in ep.values()),documented_count=covered,example_coverage_pct=round(covered*100/len(ep),1) if ep else 0,by_day=[dict(day=d,calls=v[0],errors=v[1],avg_ms=round(v[2]/v[0],2)) for d,v in sorted(days.items())],unknown_routes=unknown,activity_summary=dict(count=n,errors=errors,avg_ms=round(sum(durations)/n,2) if n else None,unknown_count=unknown_count),latency=dict(p50=percentile(.5),p95=percentile(.95),p99=percentile(.99)),status_counts=dict(statuses),method_counts=dict(methods),proxy_errors=proxy_errors,stored_logs=stored,sample_size=n,sample_limit=None,possibly_truncated=False,api_id=project['api_id'],api_name=project['name'],base_url=project.get('base_url',''),spec_id=project['active_spec_id'])
    from .contract_check import summarize
    doc["contract_summary"],_=summarize(rows,project,spec)
    doc["timeline"]=timeline(rows,f["start"],f["end"])
    return doc


def delete_logs(repository,project,owner,body):
    from .project_access import require_owner, APIError
    from .project_deletion import active
    from urllib.parse import urlencode
    if not isinstance(body,dict) or body.get('confirm')!=project['name']:raise ValueError('Подтвердите название API')
    ident=body.get('request_id');scope=body.get('scope')
    if scope not in ('one','period','all'):raise ValueError('Укажите область удаления')
    if scope=='one' and (not isinstance(ident,str) or not ident or len(ident)>128):raise ValueError('Укажите идентификатор запроса')
    if scope=='period' and not (body.get('from') or body.get('to')):raise ValueError('Укажите период удаления')
    if scope=='period' and any(not isinstance(body[k],str) for k in ('from','to') if k in body):raise ValueError('Некорректная дата')
    f=filters(urlencode({k:body[k] for k in ('from','to') if body.get(k)})) if scope=='period' else filters('')
    def change(tx):
        current=checked_project(tx,project);require_owner(current,owner)
        if body['confirm']!=current['name']:raise ValueError('Подтвердите текущее название API')
        import time
        if current.get('active_job_id') or current.get('generation_until',0)>time.time():raise APIError(409,'Отмените генерацию перед очисткой журнала')
        rows=list(scan(tx,project['api_id'],f));ids=[r['request_id'] for r in rows if scope!='one' or r['request_id']==ident]
        if scope=='all':tx.clear('logs',project['api_id'])
        else:
            for key in ids:tx.remove('logs',project['api_id'],key)
        left=list(scan(tx,project['api_id'],filters('')))
        current['log_count']=len(left);current['last_log_at']=max((r['created_at'] for r in left),default='')
        if ids:
            current['logs_revision']=current.get('logs_revision',0)+1
            current['journal_revision']=current.get('journal_revision',0)+1
        tx.put('apis',project['api_id'],current)
        return {'deleted':len(ids),'remaining':len(left)}
    return repository.transaction(change)

# Проверяет и нормализует журналы, сопоставляет маршруты и фильтрует тела.
"""Строгая ограниченная проверка журналов, сопоставление маршрутов и явное включение очистки тел."""
import csv
import io
import json
import math
import re
from functools import lru_cache
from datetime import datetime, timezone
from urllib.parse import urlsplit, unquote
from .body_policy import filter_body, sensitive_key, sensitive_value, redact

MAX_BATCH=100
MAX_IMPORT=5000
MAX_BODY=16000
METHODS={'GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS','TRACE'}





@lru_cache(maxsize=4096)
def route_pattern(route):
    parts = re.split(r'(\{[^{}]+\})', route)
    pattern = ''.join('[^/]+' if re.fullmatch(r'\{[^{}]+\}', part) else re.escape(part) for part in parts)
    literal = sum(len(part) for part in parts if not re.fullmatch(r'\{[^{}]+\}', part))
    return re.compile(pattern), literal


def match_route(method, path, spec, base_url=''):
    parsed=urlsplit(path)
    actual=unquote(parsed.path).rstrip('/') or '/'
    base=unquote(urlsplit(base_url).path).rstrip('/')
    if base and (actual==base or actual.startswith(base+'/')):
        actual=actual[len(base):] or '/'
    candidates=[]
    for ep in spec['endpoints']:
        if ep['method']!=method: continue
        route=ep['path'].rstrip('/') or '/'
        parts=route.split('/')
        pattern,literal=route_pattern(route)
        if pattern.fullmatch(actual):
            candidates.append((route==actual,sum('{' not in part for part in parts),literal,len(parts),ep['path']))
    return max(candidates)[-1] if candidates else None


def normalize_log(row, project, spec):
    if not isinstance(row,dict): raise ValueError('Запись журнала должна быть JSON-объектом')
    ident=row.get('request_id')
    if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',ident):
        raise ValueError('request_id: используйте 1-128 букв, цифр, _, -, :, .')
    method=str(row.get('method','')).upper()
    if method not in METHODS: raise ValueError('Некорректный HTTP-метод')
    path=row.get('path',row.get('route'))
    if not isinstance(path,str) or len(path)>2048 or not path.startswith('/') or '\x00' in path:
        raise ValueError('path должен начинаться с / и содержать до 2048 символов')
    # Значения параметров запроса намеренно не сохраняются: токены часто передаются в URL.
    path=urlsplit(path).path
    timestamp=row.get('timestamp',row.get('created_at'))
    try:
        dt=datetime.fromisoformat(timestamp.replace('Z','+00:00'))
        if dt.tzinfo is None: raise ValueError()
    except (AttributeError,ValueError,TypeError):
        raise ValueError('timestamp: укажите дату ISO 8601 с часовым поясом')
    status=row.get('status_code')
    duration=row.get('duration_ms')
    if type(status)!=int or not 100<=status<=599: raise ValueError('status_code: целое число 100-599')
    if type(duration) not in (int,float) or not math.isfinite(duration) or not 0<=duration<=3600000:
        raise ValueError('duration_ms: конечное число от 0 до 3600000')
    matched=match_route(method,path,spec,project.get('base_url',''))
    endpoint=next((ep for ep in spec['endpoints'] if ep['method']==method and ep['path']==matched),None)
    allowed=project.get('body_fields',[])
    bodies=[]
    for key in ('request_body','response_body'):
        value=row.get(key)
        try:
            if len(json.dumps(value,allow_nan=False).encode())>MAX_BODY: raise ValueError()
        except (ValueError,TypeError): raise ValueError('Тело журнала превышает 16000 байт или содержит некорректный JSON')
        bodies.append(filter_body(value,endpoint,status,key.split('_')[0],allowed) if project.get('capture_bodies') else None)
    if row.get('route') and matched and row['route']!=matched:
        raise ValueError('Переданный route не соответствует пути и OpenAPI')
    return {'request_id':ident,'created_at':dt.astimezone(timezone.utc).isoformat(timespec='microseconds'),
            'method':method,'path':path,'route':matched or path,'documented':bool(matched),
            'status_code':status,'duration_ms':float(duration),
            'request_json':json.dumps(bodies[0],ensure_ascii=False),'response_json':json.dumps(bodies[1],ensure_ascii=False)}


def import_rows(body):
    if not isinstance(body,dict): raise ValueError('Ожидается объект с format и content')
    text=body.get('content','')
    if not isinstance(text,str) or len(text.encode())>1_000_000: raise ValueError('Файл журнала: до 1 МБ')
    typ=body.get('format','json')
    if not isinstance(typ,str):raise ValueError('Формат: json, jsonl или csv')
    typ=typ.lower();text=text.lstrip('\ufeff')
    if typ=='json':
        try: rows=json.loads(text)
        except ValueError: raise ValueError('Некорректный JSON-файл')
        rows=rows if isinstance(rows,list) else [rows]
    elif typ=='jsonl':
        rows=[]
        for line in text.splitlines():
            if not line.strip(): continue
            try: rows.append(json.loads(line))
            except ValueError: rows.append(None)
    elif typ=='csv':
        reader=csv.DictReader(io.StringIO(text))
        rows=[]
        for item in reader:
            try:
                item['status_code']=int(item.get('status_code',''))
                item['duration_ms']=float(item.get('duration_ms',''))
                for key in ('request_body','response_body'):
                    item[key]=json.loads(item[key]) if item.get(key) else None
                rows.append(item)
            except (ValueError,TypeError): rows.append(None)
            if len(rows)>MAX_IMPORT: break
    else: raise ValueError('Формат: json, jsonl или csv')
    if len(rows)>MAX_IMPORT: raise ValueError('До 5000 записей в одном импорте')
    return rows

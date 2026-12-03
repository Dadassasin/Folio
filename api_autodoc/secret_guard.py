# Обнаруживает и предотвращает попадание секретов в обрабатываемые данные.
"""Предотвращение случайного раскрытия настроенных служебных учётных данных.

Секретные значения не выводятся. Точное сопоставление дополняет, а не заменяет
список разрешённых полей схемы. Как подстроки ищутся только достаточно длинные значения.
"""
import os
import re
import json
from urllib.parse import quote, unquote

FIELDS = ('ai_api_key','yandex_id_client_secret','session_secret','admin_token')
ENV = ('YANDEX_API_KEY','YANDEX_ID_CLIENT_SECRET','FOLIO_SESSION_SECRET','ADMIN_TOKEN',
       'AWS_ACCESS_KEY_ID','AWS_SECRET_ACCESS_KEY','AWS_SESSION_TOKEN',
       'YDB_ACCESS_TOKEN_CREDENTIALS','YDB_SERVICE_ACCOUNT_KEY_CREDENTIALS',
       'YC_TOKEN','IAM_TOKEN','YANDEX_IAM_TOKEN','YDB_TOKEN')
PLACEHOLDERS = {'local-only-token','change-this-before-cloud','REPLACE_ME','your-secret-key'}
# Распространённые форматы учётных данных, а не исчерпывающий детектор токенов всех поставщиков.
TOKEN = re.compile(r'(?<![A-Za-z0-9_-])(?:AQVN[A-Za-z0-9_-]{24,}|y0__[A-Za-z0-9_-]{24,}|t1\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}|YCAJ[A-Za-z0-9_-]{16,}|YC[A-Za-z0-9_-]{38,})(?![A-Za-z0-9_-])')


def credentials(cfg=None, extra=()):
    values=[getattr(cfg,k,'') for k in FIELDS]+[os.getenv(k,'') for k in ENV]+list(extra)
    result=set()
    for value in values:
        if not isinstance(value,str) or len(value)<8 or value in PLACEHOLDERS or value.startswith(('REPLACE','YOUR_')):continue
        result.update((value,quote(value,safe=''),json.dumps(value,ensure_ascii=False)[1:-1]))
    return tuple(sorted(result,key=lambda v:(-len(v),v)))


def contains(value, secrets):
    if isinstance(value,bytes):value=value.decode('utf-8','replace')
    if isinstance(value,str):
        decoded=value
        for _ in range(3):
            if any(s in decoded for s in secrets):return True
            next_value=unquote(decoded)
            if next_value==decoded:break
            decoded=next_value
        return False
    if isinstance(value,dict):return any(contains(k,secrets) or contains(v,secrets) for k,v in value.items())
    if isinstance(value,(list,tuple)):return any(contains(v,secrets) for v in value)
    return False


def reject(value, secrets):
    if contains(value,secrets):raise ValueError('Обнаружен служебный секрет. Удалите его из передаваемых данных.')


def redact(value,secrets,depth=0):
    if depth>80:return None
    if isinstance(value,str):return '[REDACTED]' if contains(value,secrets) or TOKEN.search(value) else value
    if isinstance(value,dict):return {k:redact(v,secrets,depth+1) for k,v in value.items() if not contains(k,secrets) and not TOKEN.search(str(k))}
    if isinstance(value,list):return [redact(v,secrets,depth+1) for v in value]
    return value


def quiet_sdk_logs():
    """Режим DEBUG SDK может содержать заголовки, подписанные запросы и данные провайдера."""
    import logging
    for name in ('openai','httpx','httpcore','boto3','botocore','urllib3','ydb','grpc'):
        logging.getLogger(name).setLevel(logging.WARNING)

# Выдаёт приватные документы и формирует заголовки для скачивания.
"""Выдача закрытых артефактов документации и файлов для скачивания."""
from .dependencies import as_dependencies
import hashlib
import re
from urllib.parse import quote
from .project_access import APIError

def export_headers(project,version,extension):
    name=re.sub(r'[^\w-]+','-',str(project.get('name') or 'api').lower()).strip('-')[:80] or 'api'
    version=re.sub(r'[^\w.-]+','-',str(version or ''))[:40].strip('.') or 'version'
    filename=f'{name}-{version}.{extension}'
    fallback=re.sub(r'[^a-zA-Z0-9_.-]+','-',filename).strip('-') or f'api.{extension}'
    return {'Content-Disposition':f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename,safe='')}"}


def artifact_response(deps,key,content_type,extra=None):
    deps = as_dependencies(deps)
    content=deps.artifacts.get(key)
    from .secret_guard import credentials, contains
    if contains(content,credentials(deps.config)):raise APIError(409,'Документ содержит служебный секрет. Проверьте исходные данные.')
    from .document_presentation import documentation_content
    original=content
    content=documentation_content(content,content_type)
    # Для крупных документов используется подписанный URL закрытого объекта. Для старых документов
    # сохраняем исходный артефакт и подписываем очищенную производную копию.
    if deps.config.db_backend=='ydb' and len(content)>300000 and hasattr(deps.artifacts,'download_url'):
        if content!=original:
            from .project_deletion import put_object
            api_id=key.split('/')[1]
            key=key+'.presentation-'+hashlib.sha256(content).hexdigest()[:24]
            put_object(deps,api_id,key,content,content_type)
        disposition=(extra or {}).get('Content-Disposition')
        url=deps.artifacts.download_url(key,content_type,content_disposition=disposition) if disposition else deps.artifacts.download_url(key,content_type)
        return {'statusCode':302,'headers':{'Location':url,
                'Cache-Control':'no-store','Referrer-Policy':'no-referrer'},'body':'','isBase64Encoded':False}
    security={'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",'X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'} if content_type.startswith('text/html') else {}
    return {'statusCode':200,'headers':{'Content-Type':content_type,**security,'X-Content-Type-Options':'nosniff','Cache-Control':'private, no-store',**(extra or {})},
            'body':content.decode('utf-8'),'isBase64Encoded':False}

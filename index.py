# Содержит точки входа HTTP-обработчика, генератора и функции восстановления.
"""Точка входа Cloud Functions: index.handler (для API и генератора)."""

def handler(event, context):
    try:
        from api_autodoc.service import cloud_handler
        return cloud_handler(event,context)
    except Exception as exc:
        # Также охватывает ошибки импорта и настройки при холодном запуске до появления диспетчера.
        import logging,json
        logging.error('API bootstrap failed (%s)',type(exc).__name__)
        headers={str(k).lower():str(v) for k,v in (event.get('headers') or {}).items()} if isinstance(event,dict) else {}
        path=str(event.get('url') or event.get('rawPath') or event.get('path') or '/') if isinstance(event,dict) else '/api'
        method=str(event.get('httpMethod') or 'GET') if isinstance(event,dict) else 'POST'
        browser=method in ('GET','HEAD') and 'application/json' not in headers.get('accept','') and not path.startswith(('/api','/proxy','/auth')) and ('text/html' in headers.get('accept','') or path in ('/','/login','/help'))
        if browser:
            from pathlib import Path
            page=Path(__file__).parent/'templates'/'emergency.html'
            body=page.read_text(encoding='utf-8') if page.is_file() else '<h1>Folio: сервис временно недоступен</h1>'
        else:body=json.dumps({'error':'Сервис временно недоступен.','code':'configuration_unavailable'},ensure_ascii=False)
        return {'statusCode':503,'headers':{'Content-Type':('text/html' if browser else 'application/json')+'; charset=utf-8','Cache-Control':'no-store','Retry-After':'30','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"},'body':body,'isBase64Encoded':False}


def generate_jobs(event, context):
    """Закрытый фоновый обработчик; не обрабатывает HTTP-операции браузера."""
    from api_autodoc.service import dependencies
    from api_autodoc.job_dispatch import worker_event
    from api_autodoc.http_response import respond
    result=worker_event(event,dependencies())
    return result if result is not None else respond(403,{'error':'Private worker requires a signed job'})


def recover_jobs(event, context):
    """Точка входа отдельной закрытой функции таймера с защитой IAM.

    Не подключайте этот обработчик к публичному HTTP-шлюзу. Таймер и права IAM функции
    настраиваются при облачном развёртывании, а не приложением.
    """
    from api_autodoc.service import dependencies
    from api_autodoc.job_dispatch import recover_pending
    deps=dependencies()
    if deps[0].db_backend!='ydb':
        raise RuntimeError('Cloud recovery requires YDB')
    result=recover_pending(deps,queued_after=60,retry_failed_dispatch=True)
    import json
    print('Folio recovery: '+json.dumps(result,sort_keys=True))
    return result

# Объединяет серверные зависимости и маршрутизирует входящие HTTP-запросы.
"""Маршрутизация API. Одна логика для локального HTTP и Yandex Cloud Functions."""
from .dependencies import Dependencies, as_dependencies
import base64
import json
import hmac
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from .config import Config
from .stores import SQLiteStore, YDBStore
from .artifacts import LocalArtifacts, S3Artifacts
from .ai import AIDescriber
from .generator import build_documentation
from .analyzer import parse_spec, utcnow
from .safety import safe_log_body
from .http_response import respond


def default_config():
    config=Config()
    config.validate()
    return config

@lru_cache(maxsize=1)
def dependencies():
    from .secret_guard import quiet_sdk_logs, credentials
    quiet_sdk_logs()
    cfg=default_config()
    if cfg.db_backend == 'sqlite':
        store=SQLiteStore(cfg.sqlite_path)
    else:
        store=YDBStore(cfg.ydb_endpoint,cfg.ydb_database,cfg.ydb_auth)
    if cfg.storage_backend == 'local':
        artifacts=LocalArtifacts(cfg.artifacts_dir)
    else:
        artifacts=S3Artifacts(cfg.s3_bucket,cfg.s3_endpoint)
    ai=AIDescriber(cfg.ai_api_key,cfg.ai_folder_id,cfg.ai_model,connect_timeout=cfg.ai_connect_timeout,read_timeout=cfg.ai_read_timeout, protected_secrets=credentials(cfg))
    return Dependencies(cfg,store,artifacts,ai)




def dispatch(method,path,body=None,headers=None,path_params=None, deps=None, raw_body=None, query=""):
    from .resilience import DatabaseUnavailable, StorageUnavailable
    from .error_pages import browser_page, error_page, unavailable
    clean_path=path.split('?',1)[0]
    # Проверка доступности не зависит ни от одного хранилища, даже при холодной инициализации.
    if clean_path=='/health' and method.upper() in ('GET','HEAD'):
        return respond(200,{'status':'ok','service':'api-autodoc'})
    try:
        try:deps=as_dependencies(deps or dependencies())
        except (ValueError,ImportError,OSError) as exc:
            import logging
            logging.error('Dependency initialization failed (%s)',type(exc).__name__)
            return error_page(503) if browser_page(method,clean_path,headers) else respond(503,{'error':'Сервис временно недоступен.','code':'configuration_unavailable'},{'Retry-After':'30'})
        if clean_path in ('/ready','/api/status') and method.upper() in ('GET','HEAD'):
            if isinstance(deps.store,YDBStore):deps.store._run('SELECT 1;')
            else:
                with deps.store._connect() as con:con.execute('SELECT 1').fetchone()
            return respond(200,{'status':'ready','database':'available'})
        from .secret_guard import credentials, contains
        secrets=credentials(deps.config)
        if clean_path in ('/products','/spec') and method.upper() in ('POST','PATCH','PUT') and contains(body,secrets):
            return respond(400,{'error':'Обнаружен служебный секрет. Удалите его из передаваемых данных.'})
        result=_dispatch(method,path,body,headers,path_params,deps,raw_body,query)
        if not clean_path.startswith('/proxy/') and contains(result.get('body',''),secrets):
            return respond(409,{'error':'Ответ содержит служебный секрет. Проверьте сохранённые данные.'})
        if result['statusCode'] in (403,404,500,502,503,504) and browser_page(method,clean_path,headers) and result['headers'].get('Content-Type','').startswith('application/json'):
            return error_page(result['statusCode'])
        return result
    except Exception as exc:
        if isinstance(exc,DatabaseUnavailable):return unavailable(method,clean_path,headers)
        if isinstance(exc,StorageUnavailable):
            return error_page(503) if browser_page(method,clean_path,headers) else respond(503,{'error':'Хранилище документации временно недоступно.','code':'storage_unavailable'},{'Retry-After':'15'})
        import logging
        logging.error('Request failed (%s)',type(exc).__name__)
        return error_page(500) if browser_page(method,clean_path,headers) else respond(500,{'error':'Внутренняя ошибка сервиса'})



def _dispatch(method,path,body=None,headers=None,path_params=None, deps=None, raw_body=None, query=""):
    cfg,store,artifacts,ai=deps or dependencies()
    method=method.upper()
    if '?' in path:
        path,embedded_query=path.split('?',1)
        query=query or embedded_query
    headers={str(k).lower():v for k,v in (headers or {}).items()}
    path_params=path_params or {}
    if path.startswith('/auth/yandex/'):
        if not cfg.platform_enabled:return respond(503,{'error':'Платформа отключена'})
        from .yandex_id import handle as oauth_handle
        return oauth_handle(method,path,query,headers,cfg,store)
    if path.startswith('/proxy/'):
        from .proxy import handle_proxy
        raw=raw_body if raw_body is not None else (json.dumps(body,ensure_ascii=False).encode() if body is not None else b'')
        return handle_proxy(method,path,raw,headers,query,(cfg,store,artifacts,ai))
    if path=='/' or path in ('/login','/connect','/help') or path.startswith(('/api/','/projects/','/help/','/share/')):
        if not cfg.platform_enabled:
            return respond(503,{'error':'Выполните миграцию и установите PLATFORM_ENABLED=true'})
        from .platform import handle
        from .project_access import APIError
        try:
            return handle(method,path,body,headers,(cfg,store,artifacts,ai),query=query)
        except APIError as exc:
            return respond(exc.status,{'error':exc.message})
        except ValueError as exc:
            return respond(400,{'error':str(exc)})
    # Новые читатели используют неизменяемые ключи запусков. Старые псевдонимы ведут к мигрированной демонстрации.
    if cfg.platform_enabled and path in ('/docs','/docs.md','/spec','/generate','/stats'):
        from .project_access import repo, DEMO, APIError
        from .platform import handle
        if repo(store).get('apis',DEMO):
            mapped={'/docs':f'/projects/{DEMO}/docs','/docs.md':f'/projects/{DEMO}/docs.md',
                    '/spec':f'/api/projects/{DEMO}/spec','/generate':f'/api/projects/{DEMO}/generate',
                    '/stats':f'/api/projects/{DEMO}/stats'}[path]
            try:
                # Исторически GET /stats был публичным. Для демонстрации он остаётся доступным только на чтение.
                if path=='/stats' and not cfg.yandex_id_enabled:
                    from .project_logs import analyze
                    return respond(200,{'endpoints':analyze((cfg,store,artifacts,ai),DEMO)[2]['endpoints']})
                return handle(method,mapped,body,headers,(cfg,store,artifacts,ai))
            except APIError as exc: return respond(exc.status,{'error':exc.message})
            except ValueError as exc: return respond(400,{'error':str(exc)})
    if path=='/health':
        return respond(200,{'status':'ok','service':'api-autodoc'})
    if path in ('/docs', '/docs.md') and method=='GET':
        from .session import admin
        from .project_access import APIError
        try:
            if admin(headers,cfg,store=store)!='legacy':return respond(404,{'error':'Документ не найден'})
        except APIError as exc:
            return respond(exc.status,{'error':exc.message})
        try:
            from .document_presentation import documentation_content
            raw=artifacts.get('generated/latest.md' if path=='/docs.md' else 'generated/latest.html')
            html=documentation_content(raw,'text/markdown' if path=='/docs.md' else 'text/html').decode('utf-8')
        except (FileNotFoundError,KeyError):
            return respond(404,{'error':'Сначала сгенерируйте документацию'})
        return {'statusCode':200,'headers':{'Content-Type':('text/markdown' if path=='/docs.md' else 'text/html')+'; charset=utf-8','Cache-Control':'private, no-store'},
                'isBase64Encoded':False,'body':html}
    if path=='/spec' and method=='POST':
        provided=str(headers.get('x-admin-token',''))
        if not provided or not hmac.compare_digest(provided,cfg.admin_token):
            return respond(403,{'error':'Неверный X-Admin-Token'})
        if not isinstance(body,dict):
            return respond(400,{'error':'Ожидается JSON с полем yaml или spec'})
        if isinstance(body.get('yaml'),str):
            raw=body['yaml'].encode('utf-8')
        elif isinstance(body.get('spec'),dict):
            raw=json.dumps(body['spec'],ensure_ascii=False).encode('utf-8')
        else:
            return respond(400,{'error':'Передайте yaml (строка) или spec (объект OpenAPI)'})
        author = body.get('author', 'API AutoDoc upload')
        if not isinstance(author, str) or not 1 <= len(author.strip()) <= 200:
            return respond(400, {'error': 'author: укажите строку от 1 до 200 символов'})
        try:
            new_spec=parse_spec(raw)
        except ValueError as exc:
            return respond(400,{'error':str(exc)})
        spec_id=uuid.uuid4().hex
        versioned_key=f'openapi/versions/{spec_id}.yaml'
        artifacts.put(versioned_key,raw,'application/yaml; charset=utf-8')
        artifacts.put('openapi/products.yaml',raw,'application/yaml; charset=utf-8')
        store.add_spec({'spec_id':spec_id,'version':new_spec['version'],
                        'author':author.strip(),'created_at':utcnow(),
                        'object_key':versioned_key})
        return respond(200,{'spec_id':spec_id,'version':new_spec['version'],
                            'endpoints':len(new_spec['endpoints'])})
    if path=='/generate' and method=='POST':
        provided=str(headers.get('x-admin-token',''))
        if not provided or not hmac.compare_digest(provided,cfg.admin_token):
            return respond(403,{'error':'Неверный X-Admin-Token'})
        if not cfg.allow_offline_generation and not ai.enabled:
            return respond(503,{'error':'YandexGPT не настроен. Обратитесь к администратору сервиса.'})
        if not cfg.allow_offline_generation and isinstance(body,dict) and body.get('use_ai') is False:
            return respond(400,{'error':'YandexGPT обязателен для генерации.'})
        try:
            result=build_documentation(store,artifacts,ai,require_ai=not cfg.allow_offline_generation)
            return respond(200,result)
        except Exception:
            # Не раскрываем потенциальные секреты/внутренние сведения во внешнем ответе.
            raise
    if path=='/stats' and method=='GET':
        if cfg.yandex_id_enabled:
            from .session import admin
            from .project_access import APIError
            try:
                if admin(headers,cfg,store=store)!='legacy':return respond(404,{'error':'Статистика не найдена'})
            except APIError as exc:return respond(exc.status,{'error':exc.message})
        return respond(200,{'endpoints':store.list_stats()})

    # Для логов пишем только обращения к документируемому API.
    route=path
    if path.startswith('/products/') and path!='/products/':
        route='/products/{id}'
    if route not in ('/products','/products/{id}'):
        return respond(404,{'error':'Маршрут не найден'})
    start=time.perf_counter()
    try:
        if method=='GET' and route=='/products':
            answer=respond(200,store.list_products())
        elif method=='GET' and route=='/products/{id}':
            ident=str(path_params.get('id') or path.rsplit('/',1)[-1])
            item=store.get_product(ident)
            answer=respond(200,item) if item else respond(404,{'error':'Товар не найден'})
        elif method=='POST' and route=='/products':
            if not isinstance(body,dict):
                answer=respond(400,{'error':'Ожидается JSON-объект'})
            else:
                name=body.get('name')
                price=body.get('price')
                if not isinstance(name,str) or not (1<=len(name.strip())<=100) or type(price) not in (float,int) or not 0<=price<=1_000_000:
                    answer=respond(400,{'error':'Требуются name (строка 1-100) и price (число 0-1000000)'})
                else:
                    item={'id':uuid.uuid4().hex[:12],'name':name.strip(),'price':float(price)}
                    store.add_product(item)
                    answer=respond(201,item)
        elif method=='DELETE' and route=='/products/{id}':
            ident=str(path_params.get('id') or path.rsplit('/',1)[-1])
            answer=respond(204,{}) if store.delete_product(ident) else respond(404,{'error':'Товар не найден'})
            if answer['statusCode']==204: answer['body']=''
        else:
            answer=respond(405,{'error':'Метод не поддерживается'})
    except Exception as exc:
        # Не включаем текст исключения: он может содержать запрос или секрет.
        import logging
        from .resilience import DatabaseUnavailable
        if isinstance(exc,DatabaseUnavailable):raise
        logging.error('Product operation failed (%s)', type(exc).__name__)
        answer=respond(500,{'error':'Внутренняя ошибка сервиса'})
    duration_ms=max(1,round((time.perf_counter()-start)*1000))
    try:
        parsed_response=json.loads(answer['body']) if answer['body'] else {}
        from .secret_guard import redact as redact_secrets, credentials
        protected=credentials(cfg)
        log_row={'request_id':str(uuid.uuid4()),
                       'created_at':datetime.now(timezone.utc).isoformat(timespec='microseconds'),
                       'method':method,'route':route,'status_code':answer['statusCode'],
                       'duration_ms':duration_ms,
                       'request_json':json.dumps(redact_secrets(safe_log_body(body or {}),protected),ensure_ascii=False),
                       'response_json':json.dumps(redact_secrets(safe_log_body(parsed_response),protected),ensure_ascii=False)}
        store.add_log(log_row)
        from .project_access import repo, DEMO
        repository=repo(store)
        def mirror(tx):
            project=tx.get('apis',DEMO)
            if project and project.get('status')=='active' and not tx.get('logs',DEMO,log_row['request_id']):
                tx.put('logs',DEMO,{**log_row,'path':redact_secrets(path,protected),'documented':True},log_row['request_id'])
                project['log_count']=project.get('log_count',0)+1
                tx.put('apis',DEMO,project)
        if cfg.platform_enabled: repository.transaction(mirror)
    except Exception:
        # Логирование обязательно: не подменяем потерю аудита успешным ответом.
        raise
    return answer


def cloud_headers(event):
    # Gateway v0.1 может передавать повторяющиеся поля Cookie в multiValueHeaders.
    # Другие повторяющиеся заголовки сохраняют однозначное представление Gateway.
    headers={str(k).lower():v for k,v in (event.get('headers') or {}).items()}
    multi={str(k).lower():v for k,v in (event.get('multiValueHeaders') or {}).items()}
    cookies=multi.get('cookie') or event.get('cookies')
    if isinstance(cookies,list) and all(isinstance(v,str) for v in cookies):
        headers['cookie']='; '.join(cookies)
    return headers


# Консервативный бюджет UTF-8 ниже ограничения Gateway в 2,5 МБ.
CLOUD_PAYLOAD_LIMIT=2_400_000

def cloud_response(result,method,path,headers):
    # Не заменяем успешные ответы операций изменения после записи. Обычные
    # контракты изменения возвращают небольшие объекты; чтение может возвращать большие предпросмотры.
    if method.upper() in ('GET','HEAD') and not path.startswith('/proxy/'):
        body=result.get('body','')
        if isinstance(body,str):
            size=len(body.encode('utf-8'))
            if size>CLOUD_PAYLOAD_LIMIT:
                return respond(413,{'error':'Ответ слишком большой для шлюза. Используйте экспорт или уменьшите объём запроса.','code':'response_too_large'})
    return result

def cloud_handler(event,context):
    try:
        from .job_dispatch import worker_event
        if isinstance(event,(str,bytes)):
            worker=worker_event(event,dependencies())
            return worker if worker is not None else respond(400,{'error':'Некорректное асинхронное событие'})
        if not isinstance(event,dict):return respond(400,{'error':'Некорректное событие'})
        method=event.get('httpMethod') or (event.get('requestContext',{}).get('http') or {}).get('method','GET')
        path=str(event.get('url') or event.get('rawPath') or event.get('path') or '/').split('?',1)[0]
        raw_input=event.get('body')
        if isinstance(raw_input,(str,bytes)):
            raw_size=len(raw_input.encode('utf-8')) if isinstance(raw_input,str) else len(raw_input)
            if raw_size>(CLOUD_PAYLOAD_LIMIT*4//3+8 if event.get('isBase64Encoded') else CLOUD_PAYLOAD_LIMIT):
                return respond(413,{'error':'Тело запроса больше разрешённого размера','code':'request_too_large'})
        if path.startswith('/proxy/'):
            from .proxy import cloud_query
            raw=event.get('body') or ''
            raw=base64.b64decode(raw,validate=True) if event.get('isBase64Encoded') else raw.encode('utf-8') if isinstance(raw,str) else raw
            if not isinstance(raw,bytes):return respond(400,{'error':'Некорректное тело запроса'})
            return dispatch(method,path,headers=cloud_headers(event),raw_body=raw,query=cloud_query(event))
        if isinstance(event,dict) and ('_autodoc_job' in event or event.get('isBase64Encoded') or (isinstance(event.get('body'),(str,bytes)) and '_autodoc_job' in str(event.get('body')))):
            worker=worker_event(event,dependencies())
            if worker is not None:return worker
        body=event.get('body')
        if event.get('isBase64Encoded') and body:
            body=base64.b64decode(body,validate=True)
        if isinstance(body,(str,bytes)) and (len(body.encode('utf-8')) if isinstance(body,str) else len(body))>CLOUD_PAYLOAD_LIMIT:
            return respond(413,{'error':'Тело запроса больше разрешённого размера'})
        if isinstance(body,(str,bytes)) and body:
            try: body=json.loads(body)
            except (json.JSONDecodeError,UnicodeDecodeError): body=None
        elif not isinstance(body,dict):
            body=None
        method=event.get('httpMethod') or (event.get('requestContext',{}).get('http') or {}).get('method','GET')
        path=event.get('url') or event.get('rawPath') or event.get('path') or '/'
        path=str(path).split('?',1)[0]
        params=event.get('pathParams') or event.get('pathParameters') or {}
        from .proxy import cloud_query
        headers=cloud_headers(event)
        return cloud_response(dispatch(method,path,body,headers,params,query=cloud_query(event)),method,path,headers)
    except (ValueError,TypeError):
        return respond(400,{'error':'Некорректные данные запроса или конфигурация сервиса'})
    except Exception as exc:
        # Причину можно посмотреть в Cloud Logging, клиенту подробности не раскрываем.
        import logging
        logging.error('Cloud request failed (%s)', type(exc).__name__)
        return respond(500,{'error':'Внутренняя ошибка сервиса'})

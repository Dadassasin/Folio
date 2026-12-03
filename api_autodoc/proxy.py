# Реализует обратный HTTP-прокси: проверяет назначение, пересылает запрос и сохраняет журнал.
"""Обратный HTTP-прокси с явным включением и ограничениями. Без произвольных адресов, перенаправлений и cookies."""
from .dependencies import as_dependencies
import base64
import hmac
import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import time
import uuid
from urllib.parse import urlsplit, unquote, urlencode
from .analyzer import utcnow
from .ingestion import MAX_BODY

METHODS={'GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS'}
MAX_PAYLOAD=512*1024
TIMEOUT=8
BLOCKED={'host','connection','keep-alive','proxy-authenticate','proxy-authorization','te','trailer','transfer-encoding','upgrade','content-length','expect','cookie','set-cookie','origin','referer','forwarded','x-admin-token','x-csrf-token','x-ingest-key','x-folio-proxy-key','accept-encoding','x-http-method-override','x-method-override'}
RESPONSE_HEADERS={'content-type','content-encoding','content-language','retry-after','www-authenticate','etag','last-modified','content-range','accept-ranges'}
TOKEN=re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def checked_path(path):
    if not isinstance(path,str) or not path.startswith('/') or len(path)>2048 or '?' in path or '#' in path:
        raise ValueError('Некорректный путь API')
    decoded=path
    for _ in range(5):
        if (decoded.startswith('//') or '\\' in decoded or any(ord(c)<32 or ord(c)==127 for c in decoded)
                or any(s in ('.','..') for s in decoded.split('/'))):
            raise ValueError('Некорректный путь API')
        next_value=unquote(decoded)
        if next_value==decoded: break
        decoded=next_value
    else: raise ValueError('Некорректное кодирование пути')
    if any(ord(c)>127 or ord(c)<=32 for c in path):raise ValueError('Используйте URL-кодирование пути')
    return path


def target_parts(cfg,base):
    try:
        parsed=urlsplit(base); host=parsed.hostname; port=parsed.port or (443 if parsed.scheme=='https' else 80)
        if not host or parsed.username or parsed.password or parsed.query or parsed.fragment:raise ValueError()
        if any(ord(c)<=32 for c in base) or '\\' in base or '%' in host:raise ValueError()
        host=host.encode('idna').decode('ascii').lower().rstrip('.')
        checked_path(parsed.path or '/')
    except (ValueError,UnicodeError,AttributeError):raise ValueError('Укажите корректный HTTPS-адрес API без параметров и пароля') from None
    local=(cfg.db_backend=='sqlite' and cfg.storage_backend=='local' and cfg.proxy_local_port>0
           and host=='127.0.0.1' and port==cfg.proxy_local_port and port!=8000 and parsed.scheme=='http')
    if not local and host=='127.0.0.1' and parsed.scheme=='http':
        if cfg.db_backend=='sqlite' and cfg.storage_backend=='local':raise ValueError('Для локального API укажите его порт в PROXY_LOCAL_PORT в .env и перезапустите Folio. Порт 8000 запрещён.')
        raise ValueError('Локальные адреса недоступны в облачном режиме')
    if not local and (parsed.scheme!='https' or port!=443):raise ValueError('Для внешнего API нужен HTTPS на порту 443')
    platform_host=urlsplit(cfg.platform_base_url).hostname
    if (not local and platform_host and host==platform_host.lower().rstrip('.')) or host in ('localhost','metadata.google.internal','metadata') or host.endswith(('.local','.internal','.localhost')):
        raise ValueError('Внутренние адреса запрещены')
    if not local:
        try:literal=ipaddress.ip_address(host)
        except ValueError:literal=None
        if literal is not None and (not literal.is_global or literal.is_multicast or literal.is_reserved or literal.is_link_local or literal.is_loopback or getattr(literal,'ipv4_mapped',None)):
            raise ValueError('Внутренние и специальные адреса запрещены')
    return host,port,parsed.path.rstrip('/'),local


def resolve_target(host,port,local):
    if local:return '127.0.0.1'
    # Закрепляем проверенный IPv4-адрес на весь запрос. Повторный DNS-поиск не выполняется.
    results=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    candidates=[]
    for family,_,_,_,sockaddr in results:
        addr=ipaddress.ip_address(sockaddr[0]); mapped=getattr(addr,'ipv4_mapped',None)
        if not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_loopback or addr.is_link_local or mapped:
            raise ValueError('Внутренние и специальные адреса запрещены')
        if family==socket.AF_INET:candidates.append(str(addr))
    if not candidates:raise ValueError('Нужен публичный IPv4-адрес API')
    return candidates[0]


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,port,ip):
        super().__init__(host,port,timeout=TIMEOUT,context=ssl.create_default_context());self.ip=ip
    def connect(self):
        raw=socket.create_connection((self.ip,self.port),self.timeout)
        try:self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except BaseException:raw.close();raise


def request_headers(headers):
    connection={x.strip().lower() for x in headers.get('connection','').split(',')}
    out={}
    for k,v in headers.items():
        k=k.lower()
        if k in BLOCKED or k in connection or k.startswith(('x-forwarded-','x-yc-','x-amzn-','x-folio-','proxy-','sec-')):continue
        if TOKEN.fullmatch(k) and isinstance(v,str) and len(v)<=8192 and not any(ord(c)<32 and c!='\t' or ord(c)==127 for c in v):out[k]=v
    out['accept-encoding']='identity'
    return out


def exchange(host,port,ip,local,method,target,raw,headers):
    conn=http.client.HTTPConnection(ip,port,timeout=TIMEOUT) if local else PinnedHTTPS(host,port,ip)
    try:
        start=time.monotonic()
        conn.request(method,target,body=raw if raw or method in {'POST','PUT','PATCH'} else None,headers=headers)
        response=conn.getresponse()
        chunks=[];size=0
        while True:
            if time.monotonic()-start>TIMEOUT:raise TimeoutError()
            chunk=response.read1(min(65536,MAX_PAYLOAD+1-size))
            if not chunk:break
            chunks.append(chunk);size+=len(chunk)
            if size>MAX_PAYLOAD:raise OverflowError()
        return response.status,{k.lower():v for k,v in response.getheaders()},b''.join(chunks)
    finally:conn.close()


def json_sample(raw,headers):
    # Без скалярных строк и произвольных двоичных данных; при приёме применяется явно включённый список разрешений.
    typ=headers.get('content-type','').split(';')[0].strip().lower()
    if not raw or len(raw)>MAX_BODY or (typ!='application/json' and not typ.endswith('+json')) or headers.get('content-encoding','identity').lower()!='identity':return None
    try:
        obj=json.loads(raw)
        if (isinstance(obj,dict) or isinstance(obj,list) and all(isinstance(x,dict) for x in obj)) and len(json.dumps(obj,ensure_ascii=False,allow_nan=False).encode())<=MAX_BODY:return obj
    except (ValueError,TypeError,RecursionError):pass
    return None


def contract_input(raw,headers):
    media=headers.get('content-type','').split(';')[0].strip().lower()
    if not raw:return {'state':'absent','media':media}
    if headers.get('content-encoding','identity').lower()!='identity' or len(raw)>MAX_BODY:return {'state':'missing','media':media}
    if media!='application/json' and not media.endswith('+json'):return {'state':'non_json' if media else 'missing','media':media}
    try:
        value=json.loads(raw)
        if len(json.dumps(value,allow_nan=False).encode())>MAX_BODY:return {'state':'missing','media':media}
        return {'state':'json','media':media,'value':value}
    except (ValueError,TypeError,RecursionError):return {'state':'invalid_json','media':media}


def log_exchange(deps,project,method,path,status,elapsed,raw,headers,answer,answer_headers,proxy_error=None):
    from .project_logs import ingest
    row={'request_id':uuid.uuid4().hex,'timestamp':utcnow(),'method':method,'path':path,'status_code':status,'duration_ms':round(elapsed*1000,3)}
    if project.get('capture_bodies'):
        row['request_body']=json_sample(raw,headers);row['response_body']=json_sample(answer,answer_headers)
    try:
        result=ingest(deps,project['api_id'],[row],source='proxy',proxy_error=proxy_error,contract_inputs={'request':contract_input(raw,headers),'response':contract_input(answer,answer_headers)} if project.get('capture_bodies') else None)
        if result['imported']!=1:raise RuntimeError('Log not saved')
        return True
    except Exception:
        # Не превращаем завершённую запись в исходный API в ошибку с повтором только из-за сбоя журналирования.
        logging.error('Folio proxy log failed');return False


def handle_proxy(method,path,raw,headers,query,deps):
    deps = as_dependencies(deps)
    from .project_access import repo, get_project, digest, APIError
    from .http_response import respond
    cfg=deps.config
    if not cfg.platform_enabled or not cfg.proxy_enabled:return respond(503,{'error':'Прокси отключён'})
    match=re.fullmatch(r'/proxy/([a-z0-9][a-z0-9-]{0,63})(/.*)?',path)
    if not match:return respond(404,{'error':'Маршрут не найден'})
    try:project=get_project(repo(deps.store),match[1])
    except APIError as exc:return respond(exc.status,{'error':exc.message})
    if not project.get('proxy_enabled'):return respond(403,{'error':'Прокси не подключён'})
    key=headers.get('x-folio-proxy-key','')
    if not key or len(key)>256 or not hmac.compare_digest(digest(key),project.get('ingest_hash','')):return respond(403,{'error':'Неверный ключ Folio'})
    from .accounts import check_active
    try:check_active(deps.store,project.get('owner_id','legacy'))
    except APIError as exc:return respond(exc.status,{'error':exc.message})
    if method not in METHODS:return respond(405,{'error':'Метод не поддерживается'})
    if len(raw)>MAX_PAYLOAD:return respond(413,{'error':'Размер запроса превышает 512 КиБ'})
    try:
        host,port,prefix,local=target_parts(cfg,project['base_url'])
        tail=checked_path(match[2] or '/')
        actual=prefix+tail
        if len(actual)>2048 or len(query)>8192 or any(ord(c)<=32 or ord(c)>127 for c in query) or '#' in query:raise ValueError('Некорректные параметры запроса')
        ip=resolve_target(host,port,local)
    except ValueError as exc:return respond(400,{'error':str(exc)})
    except OSError:return respond(502,{'error':'Не удалось определить адрес API'})
    from .secret_guard import credentials, contains
    protected=credentials(cfg)
    outgoing=request_headers(headers)
    if contains([project['base_url'],actual,query,raw,outgoing],protected):
        return respond(400,{'error':'Служебный секрет Folio нельзя передавать через прокси'})
    from .security_limits import allow_proxy
    if not repo(deps.store).transaction(lambda tx:allow_proxy(tx,cfg,project['api_id'])):
        return respond(429,{'error':'Слишком много запросов через прокси. Повторите позже.'},{'Retry-After':'60'})
    start=time.perf_counter();proxy_error=None
    try:
        status,upheaders,answer=exchange(host,port,ip,local,method,actual+('?' + query if query else ''),raw,outgoing)
    except (TimeoutError,socket.timeout):
        proxy_error="timeout";status=504;upheaders={'content-type':'application/json'};answer=b'{"error":"Upstream timeout"}'
    except (OSError,http.client.HTTPException,OverflowError,ValueError):
        proxy_error="upstream";status=502;upheaders={'content-type':'application/json'};answer=b'{"error":"Upstream unavailable or response too large"}'
    if contains([answer,upheaders],protected):
        proxy_error="upstream";status=502;upheaders={"content-type":"application/json"};answer=b'{"error":"Upstream response blocked"}'
    logged=log_exchange(deps,project,method,actual,status,time.perf_counter()-start,raw,headers,answer,upheaders,proxy_error)
    out={k:v for k,v in upheaders.items() if k in RESPONSE_HEADERS and not any(ord(c)<32 or ord(c)==127 for c in v)}
    out.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"sandbox; default-src 'none'; frame-ancestors 'none'",'X-Folio-Log':'saved' if logged else 'failed'})
    out['X-Folio-Response-Source']='proxy' if proxy_error else 'upstream'
    if not proxy_error and status==403:
        import logging
        logging.getLogger(__name__).info('Folio upstream returned HTTP 403 (not a Folio key rejection)')
    out.setdefault('content-type','application/octet-stream')
    typ=out['content-type'].split(';')[0].strip().lower()
    if typ not in ('application/json','text/plain') and not typ.endswith('+json'):out['Content-Disposition']='attachment'
    if method=='HEAD' or status in (204,304):answer=b''
    return {'statusCode':status,'headers':out,'body':base64.b64encode(answer).decode('ascii'),'isBase64Encoded':True}


def cloud_query(event):
    if isinstance(event.get('rawQueryString'),str):return event['rawQueryString']
    raw=str(event.get('url','')).partition('?')[2]
    if raw:return raw
    return urlencode(event.get('multiValueQueryStringParameters') or event.get('queryStringParameters') or {},doseq=True)

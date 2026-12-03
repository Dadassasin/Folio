# Загружает спецификацию по URL с проверкой сетевой безопасности.
"""Импорт HTTPS с ограничениями. Без учётных данных, перенаправлений, внутренних адресов и запросов к другому источнику."""
import time
import http.client
import json
from urllib.parse import urlsplit, urljoin, urldefrag
from .proxy import target_parts, resolve_target, PinnedHTTPS
from .openapi_import import MAX_BYTES, load_document, bundle_documents, walk


def download(cfg, url, remaining, deadline):
    from .secret_guard import credentials, reject
    reject(url,credentials(cfg))
    host, port, _, local = target_parts(cfg, url)
    if local or urlsplit(url).scheme != 'https':
        raise ValueError('Загрузка спецификации: только публичный HTTPS на порту 443')
    if time.monotonic() >= deadline:
        raise ValueError('Превышено время загрузки спецификации')
    conn = None
    try:
        ip = resolve_target(host, port, False)
        conn = PinnedHTTPS(host, port, ip)
        conn.timeout = max(.1, min(8, deadline-time.monotonic()))
        conn.request('GET', urlsplit(url).path or '/', headers={'Accept': 'application/json, application/yaml, text/yaml, text/plain, */*', 'Accept-Encoding':'identity','User-Agent':'Folio/5.2 OpenAPI importer'})
        response = conn.getresponse()
        if response.status != 200:
            message='Сервер спецификации вернул HTTP '+str(response.status)+'.'
            if 300<=response.status<400:message+=' Перенаправления не поддерживаются.'
            elif response.status==403:message+=' Внешний сервер отказал в доступе. Проверьте адрес или загрузите файл вручную.'
            raise ValueError(message)
        if response.getheader('Content-Encoding','identity').lower() != 'identity':
            raise ValueError('Сжатые ответы при импорте по URL не поддерживаются')
        chunks = []; size = 0
        while True:
            if time.monotonic() >= deadline: raise ValueError('Превышено время загрузки спецификации')
            chunk = response.read1(min(65536, remaining-size+1))
            if not chunk: break
            size += len(chunk)
            if size > remaining: raise ValueError('Суммарный размер спецификации и связанных файлов превышает 2 МБ')
            chunks.append(chunk)
        return b''.join(chunks)
    except (OSError, UnicodeError, http.client.HTTPException) as exc:
        raise ValueError('Не удалось загрузить спецификацию по HTTPS. Проверьте адрес и соединение.') from exc
    finally:
        if conn: conn.close()


def fetch_spec(cfg, url):
    if not isinstance(url,str) or not url or len(url)>2048: raise ValueError('Укажите URL спецификации до 2048 символов')
    # Проверяем до DNS; корневой документ и каждая ссылка проходят одинаковые проверки.
    host, port, _, local = target_parts(cfg,url)
    if local or urlsplit(url).scheme!='https': raise ValueError('Только публичный HTTPS')
    origin=(host,port)
    deadline=time.monotonic()+20
    known={}; pending=[url]; documents={}; total=0; root=None
    while pending:
        uri=pending.pop(0)
        if uri in known: continue
        if len(known)>=9: raise ValueError('Автоматическая загрузка: до 8 связанных файлов. Остальные приложите вручную.')
        h,p,_,is_local=target_parts(cfg,uri)
        if is_local or (h,p)!=origin or urlsplit(uri).scheme!='https': raise ValueError('Связанные файлы с другого хоста приложите вручную')
        raw=download(cfg,uri,MAX_BYTES-total,deadline); total+=len(raw)
        doc=load_document(raw)
        from .secret_guard import credentials, reject
        reject(doc,credentials(cfg)); known[uri]=doc
        if uri==url:
            if not isinstance(doc,dict): raise ValueError('OpenAPI должен быть объектом')
            if not (doc.get('swagger')=='2.0' or str(doc.get('openapi','')).startswith(('3.0.','3.1.','3.2.'))): raise ValueError('По адресу не найдена спецификация OpenAPI или Swagger')
            root=doc
        else: documents[uri]=raw.decode('utf-8-sig')
        for node in walk(doc):
            if not isinstance(node,dict):continue
            if any(k in node for k in ('$id','$dynamicRef','$recursiveRef')):
                # Простой объединитель не разрешает области ресурсов.
                if uri!=url or documents or any(isinstance(x,dict) and isinstance(x.get('$ref'),str) and not x['$ref'].startswith('#') for x in walk(doc)):
                    raise ValueError('Внешние ссылки с областями JSON Schema приложите и проверьте отдельно')
            ref=node.get('$ref')
            if not isinstance(ref,str) or ref.startswith('#'):continue
            target,_=urldefrag(urljoin(uri,ref))
            h,p,_,is_local=target_parts(cfg,target)
            if is_local or (h,p)!=origin or urlsplit(target).scheme!='https':raise ValueError('Связанные файлы с другого хоста приложите вручную')
            if target not in known and target not in pending:pending.append(target)
    bundled=bundle_documents(root,documents,url) if documents else root
    text=json.dumps(bundled,ensure_ascii=False,allow_nan=False,indent=2)
    if len(text.encode())>MAX_BYTES:raise ValueError('Объединённая спецификация превышает 2 МБ')
    from .analyzer import parse_spec
    parse_spec(text.encode(),url)
    return {'yaml':text,'source_url':url,'related_count':len(documents)}

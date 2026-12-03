# Разбирает YAML и JSON, разрешает ссылки, преобразует Swagger 2.0 и проверяет спецификации.
"""Автономный импорт OpenAPI с ограничениями, преобразование Swagger и проверка контракта."""
import copy
import json
import re
from urllib.parse import urljoin, urldefrag, unquote, urlsplit
from itertools import islice
import yaml

MAX_BYTES = 2_000_000
ROOT_URI = 'https://folio-bundle.invalid/openapi.yaml'
BUNDLE = 'x-folio-bundle'


def load_document(raw):
    from .spec_tree import validate_tree
    if len(raw.encode() if isinstance(raw, str) else raw) > MAX_BYTES:
        raise ValueError('OpenAPI: превышен размер 2 МБ')
    try:
        doc = yaml.safe_load(raw)
    except (yaml.YAMLError, UnicodeError, RecursionError) as exc:
        mark = getattr(exc, 'problem_mark', None)
        loc = f' Строка {mark.line+1}, столбец {mark.column+1}.' if mark else ''
        raise ValueError('Некорректный YAML/JSON в OpenAPI.' + loc) from exc
    validate_tree(doc)
    return doc


def walk(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def pointer(root, fragment):
    if not fragment:
        return root
    if not fragment.startswith('/'):
        # Якоря JSON Schema (уникальные в пределах предоставленного документа).
        targets = [n for n in walk(root) if isinstance(n, dict) and n.get('$anchor') == fragment]
        if len(targets) != 1:
            raise ValueError('Не найден или неоднозначен якорь $ref: #' + fragment)
        return targets[0]
    try:
        for part in fragment[1:].split('/'):
            part = part.replace('~1','/').replace('~0','~')
            if isinstance(root, list):
                if not part.isdigit() or (len(part)>1 and part.startswith('0')): raise ValueError()
                root = root[int(part)]
            elif isinstance(root, dict): root = root[part]
            else: raise ValueError()
        return root
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise ValueError('Не найдена цель $ref: #' + fragment) from exc


def anchor_path(root, anchor):
    paths=[]
    def visit(n,p):
        if isinstance(n,dict):
            if n.get('$anchor')==anchor: paths.append(p)
            for k,v in n.items():visit(v,p+'/'+str(k).replace('~','~0').replace('/','~1'))
        elif isinstance(n,list):
            for i,v in enumerate(n):visit(v,p+'/'+str(i))
    visit(root,'')
    if len(paths)!=1: raise ValueError('Не найден или неоднозначен якорь $ref: #'+anchor)
    return paths[0]


def bundle_documents(root, documents=None, source_url='', root_path=''):
    """Разрешаем только ссылки на загруженные документы. Без HTTP, DNS и доступа к файловой системе."""
    if documents is None or documents=={}: return root
    if not isinstance(documents,dict) or len(documents)>32: raise ValueError('До 32 связанных YAML/JSON-файлов')
    if BUNDLE in root: raise ValueError('Зарезервированный ключ '+BUNDLE)
    if not isinstance(root_path,str) or len(root_path)>2048: raise ValueError('Некорректный путь основного файла')
    base=source_url or urljoin(ROOT_URI,root_path or 'openapi.yaml')
    if not base.startswith(('http://','https://')) or not urlsplit(base).hostname or urlsplit(base).username or urlsplit(base).password or urlsplit(base).query or urlsplit(base).fragment:raise ValueError('Некорректный исходный адрес')
    def address(path):
        if not isinstance(path,str) or not path or len(path)>2048 or '\\' in path: raise ValueError('Некорректный адрес связанного файла')
        uri=urljoin(base,path); parsed=urlsplit(uri)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or parsed.query: raise ValueError('Связанные файлы: только относительные пути и HTTP(S) URL без query и fragment')
        return uri
    known={base:root}; total=len(json.dumps(root,ensure_ascii=False).encode())
    for path,raw in documents.items():
        if not isinstance(raw,str):raise ValueError('Связанные файлы должны содержать текст YAML/JSON')
        total+=len(raw.encode())
        if total>MAX_BYTES:raise ValueError('Суммарный размер OpenAPI и связанных файлов превышает 2 МБ')
        uri=address(path)
        if uri in known:raise ValueError('Повторяющийся адрес связанного файла: '+path)
        known[uri]=load_document(raw)
    # Вложенные области ресурсов требуют полного реестра JSON Schema. При отсутствии поддержки запрещаем обработку.
    for doc in known.values():
        if any(isinstance(n,dict) and any(k in n for k in ('$id','$dynamicRef','$recursiveRef')) for n in walk(doc)):
            raise ValueError('Объединение внешних ссылок с $id/$dynamicRef/$recursiveRef пока не поддерживается')
    ids={uri:'d'+str(i) for i,uri in enumerate(known) if uri!=base}
    used=set()
    def rewrite(n,uri):
        if isinstance(n,list):return [rewrite(x,uri) for x in n]
        if not isinstance(n,dict):return n
        out={k:rewrite(v,uri) for k,v in n.items() if k!='$ref'}
        if '$ref' in n:
            ref=n['$ref']
            if not isinstance(ref,str):raise ValueError('$ref должен быть строкой')
            target,frag=urldefrag(urljoin(uri,ref));frag=unquote(frag)
            if target not in known:raise ValueError('Не приложен связанный файл: '+target)
            pointer(known[target],frag)
            if frag and not frag.startswith('/'):frag=anchor_path(known[target],frag)
            prefix='' if target==base else '/'+BUNDLE+'/'+ids[target]
            if target!=base:used.add(target)
            out['$ref']='#'+prefix+frag
        return out
    result=rewrite(root,base);embedded={};done=set()
    while used-done:
        uri=sorted(used-done)[0];done.add(uri);embedded[ids[uri]]=rewrite(known[uri],uri)
    if embedded:result[BUNDLE]=embedded
    from .spec_tree import validate_tree
    validate_tree(result)
    return result


def swagger_to_openapi(doc, source_url=''):
    """Преобразуем распространённые конструкции Swagger 2.0 в OAS 3.0, не выдумывая поля."""
    if doc.get('swagger')!='2.0':return doc
    src=copy.deepcopy(doc)
    warnings=[]
    def schema(n):
        if isinstance(n,list):return [schema(x) for x in n]
        if not isinstance(n,dict):return n
        out={k:schema(v) for k,v in n.items()}
        if out.get('type')=='file':out.update(type='string',format='binary')
        if 'x-nullable' in out:out['nullable']=out.pop('x-nullable')
        ref=out.get('$ref')
        if isinstance(ref,str):
            for old,new in (('#/definitions/','#/components/schemas/'),('#/parameters/','#/components/parameters/'),('#/responses/','#/components/responses/'),('#/securityDefinitions/','#/components/securitySchemes/')):
                if ref.startswith(old):out['$ref']=new+ref[len(old):];break
        return out
    def deref(n):
        ref=n.get('$ref','') if isinstance(n,dict) else ''
        if ref.startswith('#/parameters/') or ref.startswith('#/'+BUNDLE+'/'):
            target=pointer(src,unquote(ref[1:]));return target if isinstance(target,dict) else n
        return n
    def param(p):
        p=schema(p)
        if '$ref' in p:return p
        keep=('name','in','description','required','allowEmptyValue')
        out={k:p[k] for k in keep if k in p};out['schema']={k:v for k,v in p.items() if k not in (*keep,'collectionFormat') and not k.startswith('x-')};out.update({k:v for k,v in p.items() if k.startswith('x-')})
        fmt=p.get('collectionFormat','csv');loc=p.get('in')
        if loc=='query' and p.get('type')=='array':
            out['style']={'ssv':'spaceDelimited','pipes':'pipeDelimited'}.get(fmt,'form');out['explode']=fmt=='multi'
        elif loc in ('path','header'):out.update(style='simple',explode=False)
        if fmt=='tsv':warnings.append('Swagger: collectionFormat tsv не имеет прямого аналога в OpenAPI 3.')
        return out
    def response(r,produces):
        if '$ref' in r:
            if r['$ref'].startswith('#/responses/') or r['$ref'].startswith('#/'+BUNDLE+'/'):
                r=pointer(src,unquote(r['$ref'][1:]))
            else:return schema(r)
        out={k:schema(v) for k,v in r.items() if k not in ('schema','examples','headers')}
        if 'schema' in r or r.get('examples'):
            types=list(dict.fromkeys([*(produces or ['application/json']),*r.get('examples',{})]));out['content']={t:{**({'schema':schema(r['schema'])} if 'schema' in r else {}),**({'example':r['examples'][t]} if t in r.get('examples',{}) else {})} for t in types}
        if r.get('headers'):out['headers']={k:{**({'description':v['description']} if 'description' in v else {}),'schema':schema({a:b for a,b in v.items() if a not in ('description','collectionFormat')})} for k,v in r['headers'].items()}
        return out
    root_consumes=src.get('consumes',[]);root_produces=src.get('produces',[])
    out={k:schema(v) for k,v in src.items() if k not in ('swagger','host','basePath','schemes','consumes','produces','definitions','parameters','responses','securityDefinitions','paths')}
    out['openapi']='3.0.3';out['x-folio-source-version']='2.0'
    host=src.get('host') or (urlsplit(source_url).netloc if source_url else '')
    schemes=src.get('schemes') or ([urlsplit(source_url).scheme] if source_url else [])
    path=src.get('basePath','/')
    if host and schemes:out['servers']=[{'url':s+'://'+host+path} for s in schemes if s in ('http','https')]
    elif host:out['servers']=[{'url':'//'+host+path}];warnings.append('Swagger: схема HTTP/HTTPS не указана; уточните адрес сервера.')
    else:out['servers']=[{'url':path}]
    components={'schemas':schema(src.get('definitions',{})),'parameters':{},'responses':{},'securitySchemes':{}}
    for name,p in src.get('parameters',{}).items():
        if p.get('in') not in ('body','formData'):components['parameters'][name]=param(p)
    for name,r in src.get('responses',{}).items():components['responses'][name]=response(r,root_produces)
    for name,s in src.get('securityDefinitions',{}).items():
        s=copy.deepcopy(s);typ=s.get('type')
        if typ=='basic':s.update(type='http',scheme='basic')
        if typ=='oauth2':
            flow={'implicit':'implicit','password':'password','application':'clientCredentials','accessCode':'authorizationCode'}.get(s.pop('flow',''),'')
            if not flow:raise ValueError('Swagger: неизвестный OAuth2 flow')
            s['flows']={flow:{k:s.pop(k) for k in ('authorizationUrl','tokenUrl','scopes') if k in s}}
        components['securitySchemes'][name]=s
    out['components']={k:v for k,v in components.items() if v};out['paths']={}
    for route,group in src.get('paths',{}).items():
        if not route.startswith('/'):out['paths'][route]=schema(group);continue
        if '$ref' in group:group=pointer(src,unquote(group['$ref'][1:]))
        shared=[deref(p) for p in group.get('parameters',[])];converted={k:schema(v) for k,v in group.items() if k.startswith('x-')}
        for method,op in group.items():
            if method not in ('get','put','post','delete','options','head','patch'):continue
            combined={(p.get('name'),p.get('in')):p for p in shared}
            for p in map(deref,op.get('parameters',[])):combined[(p.get('name'),p.get('in'))]=p
            params=list(combined.values());normal=[param(p) for p in params if p.get('in') not in ('body','formData')];bodies=[p for p in params if p.get('in')=='body'];forms=[p for p in params if p.get('in')=='formData']
            if len(bodies)>1 or (bodies and forms):raise ValueError('Swagger: несовместимые параметры body/formData')
            operation={k:schema(v) for k,v in op.items() if k not in ('parameters','responses','schemes','consumes','produces')}
            if normal:operation['parameters']=normal
            consumes=op.get('consumes',root_consumes)
            if bodies:
                b=bodies[0];operation['requestBody']={'required':bool(b.get('required')),'content':{t:{'schema':schema(b.get('schema',{}))} for t in (consumes or ['application/json'])}}
                if b.get('description'):operation['requestBody']['description']=b['description']
            elif forms:
                fields={p['name']:param(p)['schema'] for p in forms};required=[p['name'] for p in forms if p.get('required')];content={'type':'object','properties':fields}
                if required:content['required']=required
                operation['requestBody']={'required':bool(required),'content':{t:{'schema':content} for t in (consumes or ['multipart/form-data' if any(p.get('type')=='file' for p in forms) else 'application/x-www-form-urlencoded'])}}
            if op.get('schemes') and host:operation['servers']=[{'url':s+'://'+host+path} for s in op['schemes'] if s in ('http','https')]
            operation['responses']={str(k):response(v,op.get('produces',root_produces)) for k,v in op.get('responses',{}).items()};converted[method]=operation
        out['paths'][route]=converted
    if warnings:out['x-folio-conversion-warnings']=sorted(set(warnings))
    return out


def validation_report(spec, original=None):
    """Формальная проверка при наличии библиотеки; безопасный автономный резервный режим; диагностика, а не проверка передачи."""
    errors=[];notes=[];version=str(spec.get('openapi',''))
    def add(path,msg):
        if len(errors)<20:errors.append({'path':path,'message':msg})
    info=spec.get('info')
    if not isinstance(info,dict):add('/info','Требуется объект info')
    else:
        for key in ('title','version'):
            if not isinstance(info.get(key),str) or not info[key]:add('/info/'+key,'Требуется непустая строка')
    # Не разрешаем валидатору обращаться к удалённым областям URI или ссылкам.
    unsafe=False
    # Исходный Swagger может содержать ссылки, удалённые при преобразовании.
    checked=[spec]+([original] if original is not None and original is not spec else [])
    for doc,n in ((doc,node) for doc in checked for node in walk(doc)):
        if not isinstance(n,dict):continue
        if any(k in n for k in ('$id','$dynamicRef','$recursiveRef')):unsafe=True
        if 'jsonSchemaDialect' in n and n['jsonSchemaDialect'] not in ('https://json-schema.org/draft/2020-12/schema','https://spec.openapis.org/oas/3.1/dialect/base','https://spec.openapis.org/oas/3.2/dialect/base'):unsafe=True
        if '$schema' in n and n['$schema'] not in ('https://json-schema.org/draft/2020-12/schema','https://spec.openapis.org/oas/3.1/dialect/base','https://spec.openapis.org/oas/3.2/dialect/base'):unsafe=True
        if '$ref' in n:
            ref=n['$ref']
            if not isinstance(ref,str) or not ref.startswith('#'):unsafe=True;add('/$ref','Внешняя или некорректная ссылка: приложите связанный файл');continue
            try:pointer(doc,unquote(ref[1:]))
            except ValueError as exc:add('/$ref',str(exc))
    for route,group in (spec.get('paths') or {}).items():
        if not route.startswith('/') or not isinstance(group,dict):continue
        if '$ref' in group:continue
        for method,op in group.items():
            if method not in ('get','post','put','patch','delete','head','options','trace','query') or not isinstance(op,dict):continue
            prefix='/paths/'+route+'/'+method
            if not version.startswith('3.2.') and not op.get('responses'):add(prefix+'/responses','Требуется непустой объект responses')
            params=group.get('parameters',[])+op.get('parameters',[]) if isinstance(group.get('parameters',[]),list) and isinstance(op.get('parameters',[]),list) else []
            if not any(isinstance(p,dict) and '$ref' in p for p in params):
                names={p.get('name') for p in params if isinstance(p,dict) and p.get('in')=='path' and p.get('required') is True}
                for name in set(re.findall(r'\{([^{}]+)\}',route))-names:add(prefix+'/parameters','Не объявлен обязательный path-параметр: '+name)
    schema_engine='not-run'
    if version.startswith(('3.1.','3.2.')) and not unsafe:
        try:
            from jsonschema import Draft202012Validator
            from jsonschema.exceptions import SchemaError
            schema_engine='draft-2020-12-meta-schema'
            candidates=[]
            comps=spec.get('components',{})
            if isinstance(comps,dict) and isinstance(comps.get('schemas'),dict):candidates.extend(('/components/schemas/'+str(k),v) for k,v in comps['schemas'].items())
            for i,n in enumerate(walk(spec)):
                if isinstance(n,dict):
                    for key in ('schema','itemSchema'):
                        if key in n and isinstance(n[key],(dict,bool)):candidates.append(('/schema/'+str(i)+'/'+key,n[key]))
            for path,sch in candidates[:1000]:
                try:Draft202012Validator.check_schema(sch)
                except SchemaError as exc:add(path,'Некорректное ключевое слово JSON Schema: '+str(exc.validator or 'schema'))
            if len(candidates)>1000:notes.append('Проверено не более 1000 отдельных JSON Schema; полная проверка не гарантируется.');schema_engine='partial'
        except ImportError:notes.append('jsonschema не установлен; метасхемы не проверены.')
    elif unsafe:notes.append('Метасхемы с нестандартными URI-областями требуют отдельной проверки.')
    engine='basic'
    try:
        import openapi_spec_validator as validators
    except ImportError:
        notes.append('Формальный валидатор недоступен. Установите зависимости проекта; выполнена базовая проверка.')
    else:
        if unsafe:notes.append('Формальная проверка ограничена: внешние ссылки или нестандартные области JSON Schema не разрешаются автоматически.')
        else:
            engine='openapi-spec-validator'
            try:
                if original is not None and original.get('swagger')=='2.0' and BUNDLE not in original:
                    cls=validators.OpenAPIV2SpecValidator;target=original
                else:
                    cls=getattr(validators,'OpenAPIV32SpecValidator' if version.startswith('3.2.') else 'OpenAPIV31SpecValidator' if version.startswith('3.1.') else 'OpenAPIV30SpecValidator');target=spec
                for err in islice(cls(target).iter_errors(),20):
                    # Не выводим представление значения: сообщения валидации могут содержать конфиденциальные примеры.
                    path='/'+ '/'.join(map(str,getattr(err,'absolute_path',getattr(err,'path',[]))))
                    rule=getattr(err,'validator',None) or type(err).__name__
                    add(path,'Нарушение правила OpenAPI: '+str(rule))
            except Exception as exc:
                engine='basic';notes.append('Формальная проверка не завершена: '+type(exc).__name__)
    return {'engine':engine,'status':'invalid' if errors else 'valid' if engine!='basic' and not notes else 'partial','errors':errors,'notes':notes,'schema_engine':schema_engine}

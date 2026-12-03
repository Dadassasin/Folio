# Подготавливает сведения о контракте, замечания и сравнение версий спецификаций.
"""Вспомогательные средства представления OpenAPI. Не разрешают удалённые ссылки и не вызывают API."""
import hashlib
import json
import re
import shlex
from itertools import product, islice
from urllib.parse import urlsplit, urljoin, unquote


def valid_base(url):
    if not isinstance(url,str) or len(url)>2048 or any(ord(c)<=32 or ord(c)==127 for c in url) or any(c in url for c in ('{','}','\\')):return False
    try:
        parsed=urlsplit(url)
        _=parsed.port
        return parsed.scheme in ('http','https') and bool(parsed.hostname) and parsed.username is None and parsed.password is None and '?' not in url and '#' not in url
    except ValueError:return False


def _expanded_url(url, source_url):
    try:
        if source_url and valid_base(source_url) and not urlsplit(url).scheme:
            return urljoin(source_url,url)
    except ValueError:pass
    return url


def servers(value, source_url=""):
    result=[]
    for item in value if isinstance(value,list) else []:
        if not isinstance(item,dict) or not isinstance(item.get('url'),str):continue
        template=item['url'];url=template
        variables=item.get('variables',{})
        if not isinstance(variables,dict):variables={}
        issues=[]; choices={}; defaults={}
        keys=list(dict.fromkeys(re.findall(r'\{([^{}]+)\}',template)))
        for key in keys:
            variable=variables.get(key)
            if not isinstance(variable,dict) or not isinstance(variable.get('default'),str):
                issues.append('Нет строкового значения по умолчанию: '+key);continue
            default=variable['default'];enum=variable.get('enum',[default])
            if not isinstance(enum,list) or default not in enum or any(not isinstance(v,str) for v in enum):
                issues.append('Некорректный enum: '+key);continue
            defaults[key]=default;choices[key]=list(dict.fromkeys([default,*enum]))
        def expand(values):
            return _expanded_url(re.sub(r'\{([^{}]+)\}',lambda m:values.get(m.group(1),m.group(0)),template),source_url)
        url=expand(defaults)
        absolute=valid_base(url) and not issues
        if not absolute and not issues:
            issues.append('Нужен абсолютный HTTP(S) URL без учётных данных, query и fragment')
        variants=[];truncated=False
        if absolute and keys:
            for i,combination in enumerate(islice(product(*(choices[k] for k in keys)),33)):
                if i==32:truncated=True;break
                variant=expand(dict(zip(keys,combination)))
                if valid_base(variant) and variant!=url and variant not in variants:variants.append(variant)
        result.append({'url':url,'template':template,'description':str(item.get('description','')),
                       'variables':variables,'usable':absolute,'issues':issues,'variants':variants,'variants_truncated':truncated,
                       **{k:item[k] for k in ('name',) if k in item}})
    return result


def absolute_base(value):
    for item in value:
        if item.get('usable',True) and valid_base(item.get('url')):return item['url'].rstrip('/')
    return ''


def server_choices(server):
    if server.get('usable',True) and valid_base(server.get('url')):
        yield server['url'].rstrip('/'), True
        for url in server.get('variants',[]):
            if valid_base(url):yield url.rstrip('/'),False


def server_inventory(spec):
    """Перечисляем действующие значения серверов по умолчанию и ограниченные варианты enum без сетевого ввода-вывода."""
    candidates={}; truncated=False
    def add(server,url):
        nonlocal truncated
        if url not in candidates and len(candidates)>=1000:
            truncated=True;return None
        return candidates.setdefault(url,{'url':url,'description':server.get('description',''),'methods':0,'default_methods':0})
    for server in spec.get('servers',[]):
        for url,is_default in server_choices(server):add(server,url)
    for ep in spec.get('endpoints',[]):
        seen={}
        for server in ep.get('servers',[]):
            for url,is_default in server_choices(server):
                candidate=add(server,url)
                if candidate is not None:seen[url]=seen.get(url,False) or is_default
        for url,is_default in seen.items():
            candidates[url]['methods']+=1;candidates[url]['default_methods']+=int(is_default)
    total=len(spec.get('endpoints',[]));choices=list(candidates.values())
    for candidate in choices:candidate['covers_all']=candidate['methods']==total
    common=[x for x in choices if x['covers_all']]
    common_defaults=[x for x in common if x['default_methods']==total]
    recommended=(common_defaults[0]['url'] if len(common_defaults)==1 else common[0]['url'] if len(common)==1 else '') if not truncated else ''
    return {'candidates':choices,'recommended_url':recommended,'method_count':total,'multiple_servers':len(choices)>1,'truncated':truncated}


def compatibility(spec, source_url=""):
    warnings=set()
    def walk(value,depth=0):
        if isinstance(value,dict):
            if '$ref' in value:
                ref=str(value['$ref'])
                if not ref.startswith('#'):warnings.add('Внешние $ref не разрешены. Приложите связанные файлы при загрузке.')
                else:
                    from .openapi_import import pointer
                    try:pointer(spec,unquote(ref[1:]))
                    except ValueError:warnings.add('Не найдены некоторые схемы $ref. Проверьте ссылки.')
            for key,child in value.items():
                if key=='servers' and depth>0 and any(not re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:',s['url']) for s in servers(child,source_url)):
                    warnings.add('Относительные адреса в curl строятся от URL проекта. Проверьте их.')
                if key in ('callbacks','webhooks') and child:warnings.add('Callbacks и webhooks отображаются как элементы контракта, но не выполняются прокси.')
                if key in ('links','encoding') and child:warnings.add('Links и encoding описаны в контракте; Folio не выполняет связанные операции автоматически.')
                if key=='servers' and any(s['variants_truncated'] for s in servers(child,source_url)):
                    warnings.add('Показано до 32 комбинаций переменных каждого сервера. Другие адреса можно ввести вручную.')
                if key=='servers' and any(s['issues'] for s in servers(child,source_url)):
                    warnings.add('Некоторые адреса серверов относительные или содержат неразрешённые переменные; требуется уточнение.')
                walk(child,depth+1)
        elif isinstance(value,list):
            for child in value:walk(child,depth+1)
    walk(spec)
    version=str(spec.get('openapi',''))
    if version.startswith('3.2.'):warnings.add('OpenAPI 3.2: потоковые форматы и новые правила сериализации документируются, но не исполняются транспортом Folio.')
    elif not version.startswith(('3.0.','3.1.')):warnings.add('Версия OpenAPI вне проверенных 3.0/3.1; новые возможности могут не отображаться.')
    if not absolute_base(servers(spec.get('servers') or [{'url':'/'}],source_url)):warnings.add('Если абсолютный адрес не указан на уровне метода или пути, выберите адрес API вручную.')
    return {'warnings':sorted(warnings),'features':['HTTP-методы','Параметры и схемы','Авторизация с альтернативами','Форматы JSON, формы, файлы и текст'],
            'level':'warnings' if warnings else 'supported','openapi_version':version}


def security_options(requirements,schemes):
    if not isinstance(requirements,list):raise ValueError('OpenAPI: security должен быть массивом')
    result=[]
    for requirement in requirements:
        if not isinstance(requirement,dict):raise ValueError('OpenAPI: требование security должно быть объектом')
        option=[]
        for name,scopes in requirement.items():
            scheme=schemes.get(name,{})
            if not isinstance(scheme,dict):scheme={}
            option.append({'id':str(name),'type':scheme.get('type','unknown'),'scheme':scheme.get('scheme',''),
                'in':scheme.get('in',''),'name':scheme.get('name',''),'description':scheme.get('description',''),
                'scopes':scopes if isinstance(scopes,list) else [],'flows':scheme.get('flows',{}),'bearerFormat':scheme.get('bearerFormat',''),
                'openIdConnectUrl':scheme.get('openIdConnectUrl','')})
        result.append(option)
    return result


def security_text(options):
    if not options:return 'Авторизация не требуется по OpenAPI.'
    alternatives=[]
    for option in options:
        if not option:alternatives.append('без авторизации');continue
        terms=[]
        for item in option:
            text=item['id']+' ('+item['type']
            if item.get('scheme'):text+=' '+item['scheme']
            if item.get('name'):text+=', '+item['in']+': '+item['name']
            text+=')'
            if item.get('scopes'):text+='; scopes: '+', '.join(map(str,item['scopes']))
            terms.append(text)
        alternatives.append(' И '.join(terms))
    return ' ИЛИ '.join(alternatives)


def curl_example(ep,base_url=''):
    declared=ep.get('servers',[])
    matching=any(url==base_url.rstrip('/') for s in declared for url,_ in server_choices(s))
    override_base=(base_url if matching else absolute_base(declared)) if ep.get('servers_override') else ''
    base=override_base or (base_url if valid_base(base_url) else '') or absolute_base(declared) or 'https://api.example.com'
    if ep.get('servers_override') and ep.get('servers') and not override_base:
        override=ep['servers'][0]['url']
        if override.startswith('/') and not override.startswith('//') and not any(x in override for x in ('{','}','?','#','\\')):
            base=urljoin(base.rstrip('/')+'/',override)
    path=re.sub(r'\{([^}]+)\}',r'REPLACE_\1',ep['path'])
    url=base.rstrip('/')+'/'+path.lstrip('/')
    args=['curl','-X',ep['method'],shlex.quote(url)]
    options=ep.get('security_options',[])
    # Показываем один допустимый вариант. Не превращаем ИЛИ в обязательное И.
    selected=[] if any(not x for x in options) else (options[0] if options else [])
    for item in selected:
        if item['type']=='http':
            scheme=item.get('scheme','').lower()
            if scheme=='bearer':args+=['-H',shlex.quote('Authorization: Bearer YOUR_API_TOKEN')]
            elif scheme=='basic':args+=['-u',shlex.quote('YOUR_USERNAME:YOUR_PASSWORD')]
            elif scheme=='digest':args+=['--digest -u',shlex.quote('YOUR_USERNAME:YOUR_PASSWORD')]
            else:args+=['-H',shlex.quote('Authorization: YOUR_AUTHORIZATION_VALUE')]
        elif item['type']=='mutualTLS':args+=['--cert',shlex.quote('/path/to/client.crt'),'--key',shlex.quote('/path/to/client.key')]
        elif item['type'] in ('oauth2','openIdConnect'):args+=['-H',shlex.quote('Authorization: Bearer YOUR_API_TOKEN')]
        elif item['type']=='apiKey':
            name=item.get('name') or 'API_KEY'
            if item.get('in')=='header':args+=['-H',shlex.quote(name+': YOUR_API_KEY')]
            elif item.get('in')=='cookie':args+=['--cookie',shlex.quote(name+'=YOUR_API_KEY')]
            else:args+=['--url-query',shlex.quote(name+'=YOUR_API_KEY')]
    for p in ep.get('parameters',[]):
        if p.get('required') and p.get('in') in ('query','header','cookie'):
            flag={'query':'--url-query','header':'-H','cookie':'--cookie'}[p['in']]
            args+=[flag,shlex.quote(p['name']+(': ' if p['in']=='header' else '=')+'REPLACE_VALUE')]
    request=ep.get('request_details')
    if request:
        typ=request['content_type'];schema=request.get('schema',{})
        if not isinstance(schema,dict):schema={}
        if typ=='multipart/form-data':
            for name,field in schema.get('properties',{}).items():
                args+=['-F',shlex.quote(name+('=@/path/to/file' if isinstance(field,dict) and field.get('format')=='binary' else '=REPLACE_VALUE'))]
        elif typ=='application/x-www-form-urlencoded':
            args+=['-H',shlex.quote('Content-Type: '+typ)]
            for name in schema.get('properties',{}):args+=['--data-urlencode',shlex.quote(name+'=REPLACE_VALUE')]
        else:args+=['-H',shlex.quote('Content-Type: '+typ),'--data-binary',shlex.quote('@request-body.json' if 'json' in typ else '@/path/to/body')]
    return ' \\\n  '.join([' '.join(args[:4])]+[' '.join(args[i:i+2]) for i in range(4,len(args),2)])


def document_warnings(doc):
    """Удаляем замечание об отсутствии корневого адреса только при наличии пригодного адреса.
    Другие предупреждения валидации и операций намеренно сохраняются.
    """
    base=doc.get('base_url','')
    known=valid_base(base) or bool(doc.get('server_inventory',{}).get('recommended_url'))
    notice='Если абсолютный адрес не указан на уровне метода или пути, выберите адрес API вручную.'
    return list(dict.fromkeys(w for w in doc.get('compatibility',{}).get('warnings',[]) if not (known and w==notice)))


def document_servers(items):
    """Показываем фактический контракт, а не флаги и диагностику анализатора."""
    result=[]
    for item in items or []:
        url=item.get('url','')
        template=item.get('template',url)
        # Не выводим встроенные учётные данные и строки запроса в обзоре серверов.
        try:
            parsed=urlsplit(url)
            if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:continue
        except ValueError:continue
        if url=='/' and not item.get('description') and not item.get('variables'):continue
        row={'url':url,'description':item.get('description',''),'name':item.get('name','')}
        if template!=url:row['template']=template
        if item.get('variables'):row['variables']=item['variables']
        if item.get('variants'):row['variants']=item['variants']
        if row not in result:result.append(row)
    return result


def request_body_template(ep):
    request=ep.get('request_details') or {}
    if 'json' not in request.get('content_type',''):return None
    schema=request.get('schema')
    def build(value,depth=0):
        if depth>5 or not isinstance(value,dict):return None
        if value.get('x-sensitive') or value.get('writeOnly'):return 'REPLACE_VALUE'
        kind=value.get('type')
        if kind=='object' or 'properties' in value:
            return {k:build(v,depth+1) for k,v in list(value.get('properties',{}).items())[:30] if not isinstance(v,dict) or not v.get('readOnly')}
        if kind=='array':return [build(value.get('items',{}),depth+1)]
        if kind=='boolean':return False
        if kind in ('integer','number'):return 0
        if kind=='string':return 'REPLACE_VALUE'
        return None
    return build(schema)


def decorate_contract(doc):
    doc.setdefault('compatibility',{'warnings':[]})
    notices=document_warnings(doc)
    informative=('Callbacks и webhooks отображаются', 'Links и encoding описаны', 'Найдено несколько серверов.')
    doc['display_notes']=[w for w in notices if w.startswith(informative)]
    doc['display_warnings']=[w for w in notices if w not in doc['display_notes']]
    doc['display_servers']=document_servers(doc.get('servers',[]))
    groups={}
    for index,ep in enumerate(doc['endpoints']):
        ep['anchor']='method-'+hashlib.sha256(ep['key'].encode()).hexdigest()[:16]
        ep['legacy_anchor']='endpoint-'+str(index+1)
        ep.setdefault('tags',[])
        ep['group']=ep['tags'][0] if ep['tags'] else 'Методы API'
        ep['auth_text']=security_text(ep['security_options']) if 'security_options' in ep else 'Сведения об авторизации отсутствуют в сохранённом контракте.'
        ep['curl']=curl_example(ep,doc.get('base_url',''));ep['request_body_template']=request_body_template(ep)
        ep['display_servers']=document_servers(ep.get('servers',[])) if ep.get('servers_override') else []
        groups.setdefault(ep['group'],[]).append(ep)
    doc['method_groups']=[{'name':name,'endpoints':items} for name,items in groups.items()]
    return doc


def compare_specs(old,new):
    before={e['key']:e for e in old['endpoints']};after={e['key']:e for e in new['endpoints']}
    added=sorted(after.keys()-before.keys());removed=sorted(before.keys()-after.keys())
    changed=sorted(k for k in before.keys()&after.keys() if before[k]!=after[k])
    details=[]
    # Консервативные признаки, а не доказательство обратной совместимости.
    risks=[{'method':k,'reason':'Метод удалён'} for k in removed]
    labels={'summary':'Название метода','contract_description':'Описание','parameters':'Параметры','request_details':'Тело запроса','request_body':'Наличие тела запроса','response_details':'Ответы и схемы','responses':'Коды ответов','security_options':'Авторизация','servers':'Серверы','tags':'Группы методов','deprecated':'Устаревание'}
    for key in changed:
        a,b=before[key],after[key]
        fields=[label for field,label in labels.items() if a.get(field)!=b.get(field)]
        if not fields:fields=['Другие свойства метода']
        details.append({'method':key,'fields':fields})
        pa={(p.get('in'),p.get('name')):p for p in a.get('parameters',[])}
        pb={(p.get('in'),p.get('name')):p for p in b.get('parameters',[])}
        for ident,p in pb.items():
            if p.get('required') and not pa.get(ident,{}).get('required'):
                risks.append({'method':key,'reason':'Новый обязательный параметр: '+str(ident[1])})
        if (b.get('request_details') or {}).get('required') and not (a.get('request_details') or {}).get('required'):
            risks.append({'method':key,'reason':'Тело запроса стало обязательным'})
        for code in sorted(set(a.get('responses',[]))-set(b.get('responses',[]))):
            risks.append({'method':key,'reason':'Удалён описанный ответ HTTP '+code})
        if a.get('security_options')!=b.get('security_options'):
            risks.append({'method':key,'reason':'Изменились требования авторизации'})
    general=[label for field,label in {'servers':'Серверы','security_options':'Авторизация','security_schemes':'Схемы авторизации','description':'Описание API','metadata':'Метаданные','tags':'Группы методов','external_docs':'Внешняя документация','webhooks':'Webhooks','schemas':'Общие схемы','json_schema_dialect':'Диалект JSON Schema'}.items() if old.get(field)!=new.get(field)]
    return {'added':added,'removed':removed,'changed':changed,'contract_changed':bool(general),'contract_fields':general,'details':details,'potential_breaking':risks,'version_before':old.get('version'),'version_after':new.get('version'),'servers_changed':old.get('servers')!=new.get('servers')}

# Извлекает операции OpenAPI, сопоставляет схемы и агрегирует журналы.
"""Разбор OpenAPI и агрегирование подтверждённых журналов тестового API."""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
import yaml
from .spec_tree import validate_tree
from urllib.parse import unquote

METHODS = ('get', 'post', 'put', 'patch', 'delete', 'options', 'head', 'trace')




def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def deref(value, root, visited=()):
    """Поддержка локальных $ref; внешние URL намеренно не загружаются."""
    while isinstance(value, dict) and '$ref' in value:
        ref = value['$ref']
        if not isinstance(ref, str) or not ref.startswith('#') or ref in visited or len(visited) >= 12:
            return {'x-unresolved-ref': str(ref)}
        visited = (*visited, ref)
        from .openapi_import import pointer
        try: node=pointer(root,unquote(ref[1:]))
        except ValueError:return {'x-unresolved-ref':ref}
        value = node
    return value


def schema_summary(schema, root, depth=0, budget=None):
    """Сохраняем ключевые слова и композиции схемы; ограничиваем рекурсивное раскрытие."""
    budget=[12000] if budget is None else budget
    budget[0]-=1
    if depth >= 8 or budget[0]<0:return {'x-display-truncated': True, 'description': 'См. полную схему в исходном OpenAPI'}
    # Сохраняем отметки конфиденциальности в локальных обёртках $ref (OpenAPI 3.1 допускает соседние поля).
    # Отметка конфиденциальности не должна теряться при разрешении цепочки ссылок.
    privacy={}
    current=schema
    visited=set()
    while isinstance(current,dict):
        for key in ('readOnly','writeOnly','x-sensitive','x-secret','x-private','x-confidential','x-personal-data'):
            if current.get(key) is True:privacy[key]=True
        if str(current.get('format','')).lower() in ('password','email','idn-email','phone','telephone','ipv4','ipv6','binary','byte'):
            privacy['x-sensitive']=True
        ref=current.get('$ref')
        if not isinstance(ref,str) or not ref.startswith('#') or ref in visited or len(visited)>=12:break
        visited.add(ref)
        from .openapi_import import pointer
        try:current=pointer(root,unquote(ref[1:]))
        except ValueError:break
    schema = deref(schema, root)
    if isinstance(schema,bool):return schema
    if not isinstance(schema,dict):return {}
    if 'x-unresolved-ref' in schema:return {'unresolved_ref':schema['x-unresolved-ref']}
    result={**schema,**privacy}
    for key in ('properties','$defs','definitions','patternProperties','dependentSchemas'):
        if isinstance(schema.get(key),dict):result[key]={str(k):schema_summary(v,root,depth+1,budget) for k,v in schema[key].items()}
    for key in ('items','additionalProperties','not','if','then','else','contains','propertyNames','unevaluatedProperties','unevaluatedItems','contentSchema'):
        if key in schema and isinstance(schema[key],(dict,bool)):result[key]=schema_summary(schema[key],root,depth+1,budget)
    for key in ('allOf','anyOf','oneOf','prefixItems'):
        if isinstance(schema.get(key),list):result[key]=[schema_summary(v,root,depth+1,budget) for v in schema[key]]
    if 'allOf' in result:
        fields={};required=[]
        for part in result['allOf']:
            if isinstance(part,dict):fields.update(part.get('properties',{}));required+=part.get('required',[])
        if fields:result.update(type='object',properties={**fields,**result.get('properties',{})},required=sorted(set(required+result.get('required',[]))))
    return result


def content_schema(content, root):
    if not isinstance(content,dict) or not content:return None
    media=[]
    for typ,value in content.items():
        value=deref(value,root)
        if not isinstance(value,dict):raise ValueError('OpenAPI: описание content должно быть объектом')
        item={'content_type':str(typ),'schema':schema_summary(value.get('schema',{}),root)}
        for key in ('example','examples','encoding','itemSchema','prefixEncoding','itemEncoding','description','schemaEncoding'):
            if key in value:item[key]=schema_summary(value[key],root) if key=='itemSchema' else value[key]
        media.append(item)
    chosen=next((m for m in media if m['content_type']=='application/json'),media[0])
    return {**chosen,'alternatives':media}


def parse_spec(raw, source_url="", *, include_contract=False):
    try:
        return _parse_spec(raw,source_url,include_contract=include_contract)
    except (AttributeError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError('Некорректная структура OpenAPI: проверьте объекты, массивы и схемы') from exc


def _parse_spec(raw,source_url="",*,include_contract=False):
    if len(raw) > 2_000_000:
        raise ValueError('OpenAPI-файл больше разрешённого размера')
    try:
        spec = yaml.safe_load(raw)
    except (yaml.YAMLError, UnicodeError, RecursionError) as exc:
        mark=getattr(exc,'problem_mark',None)
        location=f' Строка {mark.line+1}, столбец {mark.column+1}.' if mark else ''
        raise ValueError('Некорректный YAML/JSON в OpenAPI.'+location) from exc
    validate_tree(spec)
    from .openapi_import import swagger_to_openapi, validation_report
    original=spec
    if isinstance(spec,dict) and spec.get('swagger')=='2.0':spec=swagger_to_openapi(spec,source_url)
    if not isinstance(spec, dict) or not str(spec.get('openapi', '')).startswith(('3.0.','3.1.','3.2.')):
        raise ValueError('Требуется Swagger 2.0 или OpenAPI 3.0/3.1/3.2')
    if 'paths' not in spec and any(isinstance(spec.get(k),dict) for k in ('webhooks','components')):spec={**spec,'paths':{}}
    if not isinstance(spec.get('paths'), dict):
        raise ValueError('В OpenAPI отсутствует paths')
    info = spec.get('info') or {}
    if not isinstance(info, dict):
        raise ValueError('OpenAPI: info должен быть объектом')
    from .contract import servers,security_options,compatibility,server_inventory,valid_base
    if source_url and not valid_base(source_url):raise ValueError("Адрес исходного OpenAPI должен быть абсолютным HTTP(S) URL без учётных данных, query и fragment")
    default_servers=spec.get('servers') or [{'url':'/'}]
    root_servers=servers(default_servers,source_url)
    schemes=(spec.get('components') or {}).get('securitySchemes',{})
    if not isinstance(schemes,dict):raise ValueError('OpenAPI: securitySchemes должен быть объектом')
    schemes={k:deref(v,spec) for k,v in schemes.items()}
    items = []
    for path, group in spec['paths'].items():
        if not isinstance(path,str) or not path.startswith('/'):continue
        group=deref(group,spec)
        if not isinstance(group, dict):
            continue
        shared = group.get('parameters', [])
        if not isinstance(shared, list):
            raise ValueError('OpenAPI: parameters должен быть массивом')
        operations=[(method,group.get(method)) for method in METHODS]
        if str(spec.get('openapi')).startswith('3.2.'):
            operations.append(('query',group.get('query')))
            extra=group.get('additionalOperations',{})
            if isinstance(extra,dict):operations.extend((k,v) for k,v in extra.items() if isinstance(k,str) and k.isascii() and k.isalpha() and k.upper() not in {m.upper() for m,_ in operations})
        for method,value in operations:
            if not isinstance(value, dict):
                continue
            # Параметры операции переопределяют параметры пути по паре (name, in).
            operation_params=value.get('parameters', [])
            if not isinstance(operation_params, list):
                raise ValueError('OpenAPI: parameters должен быть массивом')
            if not isinstance(value.get('tags',[]),list) or any(not isinstance(t,str) for t in value.get('tags',[])):raise ValueError('OpenAPI: tags должен быть массивом строк')
            params = shared + operation_params
            normalized = []
            for p in params:
                p = deref(p, spec)
                if isinstance(p, dict) and 'x-unresolved-ref' not in p:
                    normalized = [x for x in normalized if (x['name'],x['in']) != (p.get('name',''),p.get('in',''))]
                    parameter_schema=deref(p.get('schema', {}), spec)
                    normalized.append({'name': p.get('name', ''), 'in': p.get('in', ''),
                                       'required': bool(p.get('required')),
                                       'type': parameter_schema.get('type', '') if isinstance(parameter_schema,dict) else '',
                                       'description': p.get('description', ''),'schema':schema_summary(p.get('schema',{}),spec),
                                       'style':p.get('style',{'query':'form','cookie':'form','path':'simple','header':'simple'}.get(p.get('in'))),'explode':p.get('explode',p.get('style',{'query':'form','cookie':'form','path':'simple','header':'simple'}.get(p.get('in')))=='form'),'example':p.get('example'),
                                       **{k:p[k] for k in ('examples','deprecated','allowReserved','allowEmptyValue') if k in p},
                                       **({'content':content_schema(p['content'],spec)} if 'content' in p else {})})
            request = deref(value.get('requestBody') or {}, spec)
            request_info = content_schema(request.get('content'), spec) if isinstance(request, dict) else None
            if request_info:
                request_info['required'] = bool(request.get('required'))
                request_info['description']=request.get('description','')
            responses = value.get('responses', {})
            if not isinstance(responses,dict):
                raise ValueError('OpenAPI: responses должен быть объектом')
            detailed = []
            for status, response in responses.items():
                response = deref(response, spec)
                if not isinstance(response, dict):
                    response = {}
                detailed.append({'status': str(status), 'description': response.get('description', ''),
                                 'body': content_schema(response.get('content'), spec),'headers':{k:deref(v,spec) for k,v in (response.get('headers') or {}).items()},
                                 'links':response.get('links',{})})
            items.append({'method': method.upper(), 'path': str(path),
                          'key': method.upper() + ' ' + str(path),
                          'summary': value.get('summary') or value.get('description') or '',
                          'contract_description':value.get('description',''),'operation_id':value.get('operationId',''),
                          'tags':value.get('tags',[]),'deprecated':bool(value.get('deprecated')),
                          'path_summary':group.get('summary',''),'path_description':group.get('description',''),
                          'external_docs':value.get('externalDocs',{}),'operation_metadata':{k:value[k] for k in ('summary','deprecated','externalDocs') if k in value},'callbacks':{k:deref(v,spec) for k,v in (value.get('callbacks') or {}).items()},
                          'servers':servers(value.get('servers',group.get('servers',default_servers)),source_url),'servers_override':'servers' in value or 'servers' in group,
                          'security_options':security_options(value.get('security',spec.get('security',[])),schemes),
                          'parameters': normalized, 'responses': [str(v) for v in responses],
                          'response_details': detailed, 'request_body': bool(value.get('requestBody')),
                          'request_details': request_info})
    report=compatibility(spec,source_url)
    from .openapi_import import walk
    report['missing_refs']=sorted({n['$ref'].split('#',1)[0] for n in walk(spec) if isinstance(n,dict) and isinstance(n.get('$ref'),str) and not n['$ref'].startswith('#') and n['$ref'].split('#',1)[0]})[:64]
    report['source_version']=spec.get('x-folio-source-version',spec.get('openapi',''))
    report['warnings'].extend(spec.get('x-folio-conversion-warnings',[]))
    report['validation']=validation_report(spec,original)
    if report['validation']['status']!='valid':
        report['warnings'].extend(report['validation']['notes'])
        report['warnings'].extend(e['path']+': '+e['message'] for e in report['validation']['errors'])
    if 'x-display-truncated' in json.dumps(items):report['warnings'].append('Отображение некоторых схем сокращено по глубине или размеру. Скачайте исходный OpenAPI для полного контракта.')
    if any(item['type']=='unknown' for ep in items for option in ep['security_options'] for item in option):report['warnings'].append('Есть требования авторизации без распознанной схемы. Проверьте securitySchemes.')
    report['level']='warnings' if report['warnings'] else 'supported'
    result={'title': info.get('title', 'API'), 'version': str(info.get('version', 'unknown')),
            'description': info.get('description', ''), 'endpoints': items,'servers':root_servers,
            'schemas':(spec.get('components') or {}).get('schemas',{}),'security_schemes':schemes,'security_options':security_options(spec.get('security',[]),schemes),
            'compatibility':report,'metadata':info,'tags':spec.get('tags',[]),'external_docs':spec.get('externalDocs',{}),
            'webhooks':{k:deref(v,spec) for k,v in (spec.get('webhooks') or {}).items()},'json_schema_dialect':spec.get('jsonSchemaDialect',''),'source_url':source_url}
    if include_contract:result['_contract_root']=spec
    result['server_inventory']=server_inventory(result)
    if result['server_inventory']['truncated']:
        report['warnings'].append('Список серверов сокращён до 1000 адресов; укажите другой адрес вручную.')
    if result['server_inventory']['multiple_servers']:
        report['warnings'].append('Найдено несколько серверов. Прокси использует только выбранный базовый URL; автоматического переключения между серверами нет.')
    if any(ep['method'] not in {m.upper() for m in METHODS if m!='trace'} for ep in items):
        report['warnings'].append('Некоторые HTTP-методы документируются, но не поддерживаются транспортом прокси.')
    report['level']='warnings' if report['warnings'] else 'supported'
    return result


def calculate(spec, logs):
    """Анализируется переданная выборка реальных логов; негенерируемые цифры."""
    endpoints = []
    totals_by_day = Counter()
    by_route = defaultdict(list)
    for row in logs:
        by_route[(row['method'], row['route'])].append(row)
    for endpoint in spec['endpoints']:
        matching = by_route.get((endpoint['method'], endpoint['path']), ())
        total = len(matching)
        errors = sum(1 for l in matching if int(l['status_code']) >= 400)
        average = round(sum(float(l['duration_ms']) for l in matching) / total, 2) if total else 0.0
        statuses = Counter(str(int(l['status_code'])) for l in matching)
        for l in matching:
            if l.get('created_at'):
                totals_by_day[str(l['created_at'])[:10]] += 1
        examples = []
        seen_statuses = set()
        # Успешный HTTP-статус не означает успешную проверку контракта. Сохраняем
        # историческую статистику статусов, но не публикуем тело с известным нарушением.
        def example_rank(row):
            check=row.get('contract_check') or {}
            state=check.get('state','unknown')
            has_body=any(row.get(k) not in (None,'null','') for k in ('request_json','response_json'))
            return (int(row['status_code']) >= 400,
                    {'valid':0,'partial':1,'unknown':2}.get(state,3), not has_body,
                    str(row.get('created_at','')),str(row.get('request_id','')))
        for l in sorted(matching, key=example_rank):
            if l.get('proxy_error') or l.get('_historical_violation') or (l.get('contract_check') or {}).get('state')=='violation':continue
            if len(examples) >= 3:
                break
            try:
                request = json.loads(l['request_json'])
                response = json.loads(l['response_json'])
            except (ValueError, TypeError):
                continue
            status = int(l['status_code'])
            if status in seen_statuses:
                continue
            seen_statuses.add(status)
            examples.append({'status': status, 'request': request, 'response': response, 'validation': (l.get('contract_check') or {}).get('state','unknown')})
        endpoints.append({**endpoint, 'count': total, 'errors': errors,
                          'status_counts': dict(sorted(statuses.items())),
                          'error_pct': round(errors / total * 100, 1) if total else 0,
                          'avg_ms': average, 'has_example': bool(examples), 'examples': examples,
                          'description': endpoint.get('contract_description') or endpoint['summary'], 'description_source': 'openapi'})
    documented_count = sum(bool(x['has_example']) for x in endpoints)
    return {'title': spec['title'], 'version': spec['version'], 'description': spec['description'],
            'schemas':spec.get('schemas',{}),'servers':spec.get('servers',[]),'security_schemes':spec.get('security_schemes',{}),
            'compatibility':spec.get('compatibility',{}),
            **{k:spec[k] for k in ('metadata','tags','external_docs','webhooks','json_schema_dialect','server_inventory') if k in spec},
            'endpoints': endpoints, 'total_requests': sum(x['count'] for x in endpoints),
            'documented_count': documented_count,
            'example_coverage_pct': round(documented_count / len(endpoints) * 100, 1) if endpoints else 0,
            'by_day': [{'day': d, 'calls': n} for d, n in sorted(totals_by_day.items())],
            'generated_at': utcnow(), 'sample_limit': 3000,
            'possibly_truncated': len(logs) >= 3000}

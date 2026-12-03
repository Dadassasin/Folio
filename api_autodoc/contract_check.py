# Проверяет фактические HTTP-запросы и ответы на соответствие OpenAPI.
"""Автономные проверки контракта с ограничениями. Сохраняются только безопасные коды диагностики и пути схемы."""
from collections import Counter
from itertools import islice
from urllib.parse import unquote
from jsonschema import Draft4Validator, Draft202012Validator, FormatChecker
from .body_policy import sensitive_key, sensitive_value
from .analyzer import deref
from .openapi_import import pointer

LABELS={'type':'Несовпадение типа','required':'Отсутствует обязательное поле','additionalProperties':'Недопустимое дополнительное поле','enum':'Значение вне enum','const':'Несовпадение с const','minLength':'Строка короче допустимой','maxLength':'Строка длиннее допустимой','minimum':'Число меньше допустимого','maximum':'Число больше допустимого','exclusiveMinimum':'Нарушена нижняя граница','exclusiveMaximum':'Нарушена верхняя граница','multipleOf':'Нарушена кратность числа','minItems':'Недостаточно элементов массива','maxItems':'Слишком много элементов массива','uniqueItems':'Повторяющиеся элементы массива','minProperties':'Недостаточно полей','maxProperties':'Слишком много полей','oneOf':'Не выполнено условие oneOf','anyOf':'Не выполнено условие anyOf','not':'Нарушено условие not','format':'Несовпадение формата','false':'Схема запрещает значение','contains':'Не выполнено условие contains','unevaluatedProperties':'Недопустимое дополнительное поле','dependentRequired':'Отсутствует зависимое поле','schema':'Нарушение схемы','status':'HTTP-статус отсутствует в OpenAPI','route':'Маршрут отсутствует в OpenAPI','media':'Тип содержимого отсутствует в OpenAPI','required_body':'Отсутствует обязательное тело запроса','invalid_json':'Некорректный JSON'}
REASONS={'legacy':'Запись создана до проверки контракта','changed':'Спецификация или маршрут изменились','disabled':'Сбор реальных данных отключён','missing':'Нет полного исходного тела','unsupported':'Схема или формат не поддерживаются проверкой','proxy':'Ошибка транспорта прокси','no_schema':'Схема тела не задана','unknown_media':'Не удалось определить формат тела','limit':'Превышен предел сложности проверки'}

class Unsupported(Exception): pass


def schema_for_validation(schema,root,direction,old):
    budget=[600]; branches=[0]; names=set(); combinations=[1]
    def visit(s,depth=0,refs=()):
        budget[0]-=1
        if budget[0]<0 or depth>24:raise Unsupported()
        if isinstance(s,bool):
            if old:raise Unsupported()
            return s
        if not isinstance(s,dict):raise Unsupported()
        if any(k in s for k in ('$id','$schema','$dynamicRef','$recursiveRef','$anchor','$dynamicAnchor','pattern','patternProperties','discriminator','contentSchema','dependencies','$vocabulary')):raise Unsupported()
        if old and any(k in s for k in ('prefixItems','const','dependentRequired','minContains','maxContains')):raise Unsupported()
        if s.get('format') and s['format'] not in ('date','date-time','time','email','ipv4','ipv6','uuid','uri','uri-reference','hostname','int32','int64','float','double','password','byte','binary'):raise Unsupported()
        if '$ref' in s:
            ref=s['$ref']
            if not isinstance(ref,str) or not ref.startswith('#/') or ref in refs:raise Unsupported()
            target=visit(pointer(root,unquote(ref[1:])),depth+1,(*refs,ref))
            if old:return target
            siblings={k:v for k,v in s.items() if k!='$ref'}
            return {'allOf':[target,visit(siblings,depth+1,refs)]} if siblings else target
        out=dict(s)
        props=s.get('properties',{})
        if isinstance(props,dict):
            names.update(k for k in props if isinstance(k,str) and len(k)<=80 and not sensitive_key(k) and not sensitive_value(k))
            out['properties']={k:visit(v,depth+1,refs) for k,v in props.items()} if 'properties' in s else props
            if isinstance(s.get('required'),list):
                blocked='readOnly' if direction=='request' else 'writeOnly'
                out['required']=[k for k in s['required'] if not (isinstance(deref(props.get(k),root),dict) and deref(props.get(k),root).get(blocked) is True)]
        for k in ('allOf','anyOf','oneOf','prefixItems'):
            if k in s:
                if not isinstance(s[k],list):raise Unsupported()
                branches[0]+=len(s[k])
                if k in ('oneOf','anyOf'):combinations[0]*=max(1,len(s[k]))
                if branches[0]>32 or combinations[0]>128:raise Unsupported()
                out[k]=[visit(v,depth+1,refs) for v in s[k]]
        for k in ('items','additionalProperties','not','if','then','else','contains','propertyNames','unevaluatedProperties','unevaluatedItems'):
            if k in s:
                if old and k in ('if','then','else','contains','propertyNames','unevaluatedProperties','unevaluatedItems'):raise Unsupported()
                if isinstance(s[k],bool) and old and k=='additionalProperties':continue
                out[k]=visit(s[k],depth+1,refs)
        for k in ('dependentSchemas',):
            if k in s:
                if old or not isinstance(s[k],dict):raise Unsupported()
                out[k]={n:visit(v,depth+1,refs) for n,v in s[k].items()}
        if old and s.get('nullable') is True and isinstance(s.get('type'),str):out['type']=[s['type'],'null']
        # OpenAPI 3.0 использует логические значения exclusiveMinimum/Maximum.
        return out
    return visit(schema),names


def check_schema(value,schema,root,direction):
    try:
        if root.get('jsonSchemaDialect') not in (None,'','https://spec.openapis.org/oas/3.1/dialect/base','https://json-schema.org/draft/2020-12/schema'):raise Unsupported()
        old=str(root.get('openapi','')).startswith('3.0.')
        cls=Draft4Validator if old else Draft202012Validator
        compiled,names=schema_for_validation(schema,root,direction,old)
        cls.check_schema(compiled)
        def count(v,depth=0):
            if depth>24:raise Unsupported()
            if isinstance(v,dict):return 1+sum(count(x,depth+1) for x in v.values())
            if isinstance(v,list):return 1+sum(count(x,depth+1) for x in v)
            return 1
        if count(value)>1000:return None,'limit'
        checker=FormatChecker(formats=['date','date-time','time','email','ipv4','ipv6','uuid','uri','uri-reference','hostname'])
        errors=[]
        for e in islice(cls(compiled,format_checker=checker).iter_errors(value),6):
            code=e.validator if e.validator in LABELS else 'false' if e.schema is False else 'schema'
            path='$'+''.join('[]' if isinstance(k,int) else '.'+k if k in names else '.*' for k in e.absolute_path)
            paths=[path]
            if code=='required' and isinstance(e.instance,dict):
                missing=[k for k in e.validator_value if k not in e.instance and k in names]
                paths=[path+'.'+k for k in missing[:5]] or paths
            for p in paths:
                item={'code':code,'path':p[:240]}
                if code=='type':
                    types={'null','boolean','integer','number','string','array','object'}
                    expected=e.validator_value if isinstance(e.validator_value,list) else [e.validator_value]
                    item['expected_types']=[t for t in expected if isinstance(t,str) and t in types]
                    val=e.instance
                    item['actual_type']='null' if val is None else 'boolean' if type(val) is bool else 'integer' if type(val) is int else 'number' if type(val) is float else 'string' if isinstance(val,str) else 'array' if isinstance(val,list) else 'object' if isinstance(val,dict) else 'unknown'
                if item not in errors and len(errors)<6:errors.append(item)
        return errors,''
    except Exception:
        # Некорректный или неподдерживаемый контракт не должен блокировать реальный HTTP-обмен.
        return None,'unsupported'


def body_input(row,direction):
    key=direction+'_body';value=row.get(key)
    media=row.get(direction+'_content_type','')
    media=media.split(';')[0].strip().lower() if isinstance(media,str) else ''
    # Null в старых прямых журналах или CSV неоднозначен; явный признак наличия устраняет неоднозначность.
    present=key in row and (value is not None or row.get(direction+'_body_present') is True)
    return {'state':('non_json' if media and media!='application/json' and not media.endswith('+json') else 'json') if present else 'missing','value':value,'media':media}


def media_choice(content,media):
    if not isinstance(content,dict) or not content:return None,'no_schema'
    if media:
        keys=[k for k in (media,media.split('/')[0]+'/*','*/*') if k in content]
        if not keys:return None,'media'
        return content[keys[0]],''
    keys=[k for k in content if k=='application/json' or k.endswith('+json')]
    if len(content)==1 and len(keys)==1:return content[keys[0]],''
    return None,'unknown_media'


def check_exchange(row,project,spec,route,inputs=None,proxy_error=None):
    root=spec.get('_contract_root',{});status=str(row['status_code']);checks={};issues=[]
    def add(direction,code,path='$'):
        issues.append({'direction':direction,'code':code,'path':path})
    def finish(direction,state,reason=''):
        checks[direction]={'state':state,**({'reason':reason} if reason else {})}
    if proxy_error:
        for d in ('request','response','status'):finish(d,'unknown','proxy')
    elif not route:
        add('route','route');finish('status','unknown','no_schema')
        for d in ('request','response'):finish(d,'unknown','no_schema')
    else:
        group=deref(root.get('paths',{}).get(route,{}),root)
        op=deref(group.get(row['method'].lower(),{}),root) if isinstance(group,dict) else {}
        if not isinstance(op,dict):op={}
        responses={str(k).upper():v for k,v in (op.get('responses') or {}).items()}
        response=next((responses[k] for k in (status,status[0]+'XX','DEFAULT') if k in responses),None)
        if response is None:add('status','status');finish('status','violation')
        else:finish('status','valid')
        for d,detail in (('request',deref(op.get('requestBody',{}),root)),('response',deref(response,root))):
            if not project.get('capture_bodies'):finish(d,'unknown','disabled');continue
            if not isinstance(detail,dict):finish(d,'unknown','no_schema');continue
            if 'x-unresolved-ref' in detail:finish(d,'unknown','unsupported');continue
            inp=(inputs or {}).get(d) or body_input(row,d)
            state=inp['state'];media=inp.get('media','');content=detail.get('content')
            if state=='absent' and d=='request' and detail.get('required') is True:
                add(d,'required_body');finish(d,'violation');continue
            if state=='absent' and not content:finish(d,'not_applicable');continue
            if state=='absent' and d=='request' and not detail.get('required'):finish(d,'not_applicable');continue
            if state not in ('json','invalid_json','non_json'):
                finish(d,'unknown','missing');continue
            selected,reason=media_choice(content,media)
            if reason=='media':add(d,'media');finish(d,'violation');continue
            if reason:finish(d,'unknown',reason);continue
            if state=='invalid_json':add(d,'invalid_json');finish(d,'violation');continue
            if state!='json':finish(d,'unknown','unsupported');continue
            selected=deref(selected,root)
            if not isinstance(selected,dict) or 'schema' not in selected:finish(d,'unknown','no_schema');continue
            errors,reason=check_schema(inp['value'],selected['schema'],root,d)
            if errors is None:finish(d,'unknown',reason);continue
            for item in errors:
                add(d,item['code'],item['path'])
                if item['code']=='type':issues[-1].update(expected_types=item.get('expected_types',[]),actual_type=item.get('actual_type','unknown'))
            finish(d,'violation' if errors else 'valid')
    result='violation' if issues else 'unknown' if all(x['state']=='unknown' for x in checks.values()) else 'partial' if any(x['state']=='unknown' for x in checks.values()) else 'valid'
    return {'spec_id':project['active_spec_id'],'route':route or '', 'state':result,'checks':checks,'issues':issues[:13]}


def current_check(row,project,route):
    check=row.get('contract_check')
    if isinstance(check,dict) and check.get('state')=='unknown' and 'reason' in check:return check
    if not isinstance(check,dict) or check.get('spec_id')!=project['active_spec_id'] or check.get('route')!=(route or ''):
        return {'state':'unknown','reason':'changed' if check else 'legacy','issues':[],'checks':{}}
    return check


def summarize(rows,project,spec):
    from .ingestion import match_route
    counts=Counter(); grouped=Counter(); per_method={}; reasons=Counter()
    for row in rows:
        route=match_route(row['method'],row.get('path') or row['route'],spec,project.get('base_url',''))
        check=current_check(row,project,route);counts[check['state']]+=1
        if check.get('reason'):reasons[check['reason']]+=1
        key=(row['method'],route or '')
        items=per_method.setdefault(key,Counter())
        for issue in {(i['direction'],i['code'],i['path']) for i in check['issues']}:
            items[issue]+=1
            grouped[(key[0],key[1],*issue)]+=1
    def entry(key,count):
        direction,code,path=key
        return {'direction':direction,'code':code,'path':path,'count':count,'label':LABELS.get(code,LABELS['schema'])}
    return {'counts':dict(counts),'reasons':dict(reasons),'issues':[{'method':k[0],'route':k[1],**entry(k[2:],n)} for k,n in grouped.most_common(50)],'distinct_issues':len(grouped)}, {key:[entry(k,n) for k,n in items.most_common(20)] for key,items in per_method.items()}

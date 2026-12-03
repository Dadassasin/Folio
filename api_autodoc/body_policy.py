# Отбирает допустимые поля тел запросов и ответов по схемам и правилам безопасности.
"""Консервативное сохранение JSON-примеров для конкретной операции. Без удалённых ссылок.

Допустимы только явно объявленные свойства схемы; при отсутствующей или неоднозначной схеме
сохранение запрещено. Прежний явный список разрешений сохранён как режим совместимости.
"""
import re
from .secret_guard import TOKEN

MASK='[REDACTED]'
_SECRET=('password','passwd','passphrase','token','authorization','apikey','secret','cookie','session','privatekey','credential','cardnumber','creditcard','cvv','cvc','pin','otp','ssn','socialsecurity','taxid','passport')
_PERSONAL=('email','phone','mobile','telephone','username','firstname','lastname','fullname','birthdate','dateofbirth','streetaddress','postaladdress','ipaddress','personalnumber','nationalid','phonenumber','bankaccount','iban','routingnumber','insurance','medicalrecord','biometric')
_FORMATS={'password','email','idn-email','phone','telephone','ipv4','ipv6','binary','byte'}
_EMAIL=re.compile(r'(?<![^\s@])[^\s@]+@[^\s@]+\.[^\s@]+')
_CREDENTIAL=re.compile(r'(?i)(?:\b(?:bearer|basic)\s+[A-Za-z0-9+/=_\-.]+|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:password|passwd|api[_ -]?key|access[_ -]?token|secret)\s*[:=]\s*\S+|\bhttps?://[^/\s]+:[^/\s]+@|\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|AKIA[A-Z0-9]{16})\b)')
_PHONE=re.compile(r'(?<!\w)\+\d[\d .()\-]{6,}\d(?!\w)')


def sensitive_key(key):
    raw=str(key).lower()
    if any(word in raw for word in ('пароль','токен','секрет','телефон','паспорт','снилс','почта','фамилия','отчество','адрес')):return True
    normal=re.sub(r'[^a-z0-9]','',raw)
    return any(x in normal for x in _SECRET+_PERSONAL) or normal in {'address','dob','login','inn','snils','pin','otp','pinCode'.lower()}


def sensitive_value(value):
    if not isinstance(value,str):return False
    return bool(('@' in value and _EMAIL.search(value)) or _CREDENTIAL.search(value) or TOKEN.search(value) or ('+' in value and _PHONE.search(value)))


def _blocked(schema,direction):
    return (not isinstance(schema,dict) or any(k in schema for k in ('unresolved_ref','x-unresolved-ref','x-display-truncated','$ref'))
            or str(schema.get('format','')).lower() in _FORMATS or any(schema.get(k) is True for k in ('x-sensitive','x-secret','x-private','x-confidential','x-personal-data'))
            or (direction=='request' and schema.get('readOnly') is True)
            or (direction=='response' and schema.get('writeOnly') is True))


def _intersection(left,right):
    if left==MASK or right==MASK:return MASK
    if isinstance(left,dict) and isinstance(right,dict):return {k:_intersection(v,right[k]) for k,v in left.items() if k in right}
    if isinstance(left,list) and isinstance(right,list):return [_intersection(a,b) for a,b in zip(left,right)]
    return left if left==right else None


def _schema_filter(value,schema,direction,depth=0):
    if depth>8 or not isinstance(schema,dict) or not schema:return None
    if _blocked(schema,direction):return None
    if any(k in schema for k in ('if','then','else','not','dependentSchemas','patternProperties','prefixItems')):return None
    parts=schema.get('allOf',[])
    if isinstance(parts,list) and any(_blocked(p,direction) for p in parts):return None
    # Варианты JSON Schema не угадываются. Оставляем только данные, безопасные при каждом
    # возможном варианте; специфические поля ветвей могут быть потеряны, но не расширены.
    variants=schema.get('oneOf',schema.get('anyOf'))
    if isinstance(variants,list) and variants:
        if len(variants)>32:return None
        base={k:v for k,v in schema.items() if k not in ('oneOf','anyOf')}
        results=[_schema_filter(value,v,direction,depth+1) for v in variants]
        if base.get('properties') or base.get('items') or base.get('type') in ('string','integer','number','boolean'):
            results.append(_schema_filter(value,base,direction,depth+1))
        result=results[0]
        for other in results[1:]:result=_intersection(result,other)
        return result
    if value is None:return None
    typ=schema.get('type')
    types=typ if isinstance(typ,list) else [typ]
    if isinstance(value,dict):
        if typ is not None and 'object' not in types:return None
        props=schema.get('properties')
        if not isinstance(props,dict):return None
        # schema_summary разрешает локальные ссылки и объединяет свойства allOf;
        # проверяем также каждое объявление, чтобы последующая ветвь не отменила конфиденциальность.
        result={}
        for key,child in list(value.items())[:100]:
            if key not in props or sensitive_key(key):continue
            field=props[key]
            if _blocked(field,direction):continue
            constraints=[field]
            for part in schema.get('allOf',[]) if isinstance(schema.get('allOf'),list) else []:
                if isinstance(part,dict) and isinstance(part.get('properties'),dict) and key in part['properties']:
                    constraints.append(part['properties'][key])
            if any(_blocked(x,direction) for x in constraints):continue
            filtered=_schema_filter(child,field,direction,depth+1)
            for other in constraints[1:]:filtered=_intersection(filtered,_schema_filter(child,other,direction,depth+1))
            if filtered is not None or child is None:result[key]=filtered
        return result
    if isinstance(value,list):
        if typ is not None and 'array' not in types:return None
        items=schema.get('items')
        if not isinstance(items,dict):return None
        return [_schema_filter(x,items,direction,depth+1) for x in value[:10]]
    if isinstance(value,str):
        if 'string' not in types:return None
        return MASK if sensitive_value(value) else value[:1000]
    if type(value) is bool:return value if 'boolean' in types else None
    if type(value) is int:return value if 'integer' in types or 'number' in types else None
    if type(value) is float:return value if 'number' in types else None
    return None


def _json_schemas(detail):
    if not isinstance(detail,dict):return []
    choices=detail.get('alternatives') or [detail]
    return [x.get('schema') for x in choices if isinstance(x,dict) and (x.get('content_type')=='application/json' or str(x.get('content_type','')).endswith('+json'))]


def _response_detail(endpoint,status):
    responses={str(x['status']).upper():x.get('body') for x in endpoint.get('response_details',[])}
    return responses.get(str(status),responses.get(str(status)[0]+'XX',responses.get('DEFAULT')))


def filter_body(value,endpoint,status,direction,allowed=()):
    if value is None:return None
    if allowed:
        # Явный старый ручной режим, не используемый по умолчанию в новых проектах. Сохранён
        # для существующих установок, спецификации которых не содержат схемы тел.
        return redact(value,allowed)
    if not endpoint:return None
    detail=endpoint.get('request_details') if direction=='request' else _response_detail(endpoint,status)
    schemas=_json_schemas(detail)
    if not schemas:return None
    results=[_schema_filter(value,s,direction) for s in schemas]
    result=results[0]
    for other in results[1:]:result=_intersection(result,other)
    return result


SENSITIVE={"password","passwd","token","accesstoken","refreshtoken","authorization","apikey","secret","cookie","session","clientsecret","setcookie"}

def redact(value, allowed, depth=0):
    if depth>8: return '[truncated]'
    if isinstance(value,dict):
        result={}
        for key,child in list(value.items())[:100]:
            normal=re.sub('[^a-z0-9]','',str(key).lower())
            if any(word in normal for word in SENSITIVE) or sensitive_key(key): result[str(key)]='[REDACTED]'
            elif key in allowed:
                result[str(key)]=redact(child,allowed,depth+1)
        return result
    if isinstance(value,list): return [redact(x,allowed,depth+1) for x in value[:10]]
    if isinstance(value,str): return '[REDACTED]' if sensitive_value(value) else value[:1000]
    if value is None or isinstance(value,(int,float,bool)): return value
    return None

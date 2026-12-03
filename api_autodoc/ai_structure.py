# Определяет структуру ответа модели и проверяет допустимость текстовых пояснений.
"""Структурированные пояснения с ограничениями. Контракт OpenAPI остаётся источником истины."""
import json
import re
import unicodedata
from jsonschema import Draft7Validator
from .text import plain_prose
from .body_policy import sensitive_value

VERSION = 5
MAX_OUTPUT = 3500
SECTIONS = ('parameters', 'request_fields', 'responses', 'response_fields', 'example_explanations', 'observations')
PREFIXES = dict(zip(SECTIONS, 'pfrseo'))


def response_schema():
    # Используем документированное подмножество json_schema Yandex Chat Completions. Проверка
    # ссылок и ограничений длины также выполняется локально.
    item = {'type': 'object', 'properties': {'ref': {'type': 'string'}, 'description': {'type': 'string'}},
            'required': ['ref', 'description'], 'additionalProperties': False}
    properties = {'description': {'type': 'string'}, 'api_overview': {'type': 'string'}, **{k: {'type': 'array', 'items': item} for k in SECTIONS}}
    return {'name': 'folio_method_documentation', 'schema': {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}}


def observed_facts(endpoint):
    """Сообщаем только точные воспроизводимые наблюдения, а не заключение о соответствии схеме."""
    declared = {str(x).upper() for x in (endpoint.get('responses') or [])}
    facts = []
    for status, count in sorted(endpoint.get('observed_status_counts',endpoint.get('status_counts', {})).items()):
        status = str(status)
        if not re.fullmatch(r'[1-5][0-9]{2}', status) or type(count) is not int or count <= 0:
            continue
        if status not in declared and status[0]+'XX' not in declared and 'DEFAULT' not in declared:
            facts.append({'kind': 'undocumented_status', 'status': status, 'count': count,
                          'text': f'HTTP {status} отсутствует в OpenAPI. В выборке зарегистрировано ответов: {count}.'})
    for item in endpoint.get('contract_findings',[]):
        if item['code']=='status':continue # Уже описано с помощью количества HTTP-статусов.
        direction={'request':'Запрос','response':'Ответ'}.get(item['direction'],'Контракт')
        facts.append({'kind':'contract_violation','count':item['count'],'text':f"{direction}: {item['label']} ({item['path']}). Записей с нарушением: {item['count']}."})
    return facts[:20]


def schema_fields(schema, limit=40):
    """Ограниченный обход явно объявленных полей, включая элементы массивов.

    Пути JSON Pointer служат отображаемыми метками; без вывода новых полей или семантики объединений.
    """
    rows=[]
    def walk(node,path=(),depth=0):
        if not isinstance(node,dict) or depth>8 or len(rows)>=limit:return
        properties=node.get('properties')
        if isinstance(properties,dict):
            for name,field in properties.items():
                if len(rows)>=limit:break
                if not isinstance(name,str) or not isinstance(field,dict):continue
                parts=path+(name,)
                pointer='/'+'/'.join(part.replace('~','~0').replace('/','~1') for part in parts)
                rows.append({'name':name,'path':pointer,'nested':bool(path), 'type':field.get('type',''),
                             'schema_description':str(field.get('description',''))[:180]})
                walk(field,parts,depth+1)
        if isinstance(node.get('items'),dict):walk(node['items'],path+('*',),depth+1)
    walk(schema)
    return rows


def targets(payload):
    """Ссылки указывают только на факты, действительно переданные модели, а не придуманные имена."""
    request = payload.get('request_details') or {}
    schema = request.get('schema') or {}
    response_fields=[]
    for response in (payload.get('response_details') or []):
        if not isinstance(response,dict):continue
        body=response.get('body') or {}
        for field in schema_fields(body.get('schema'),limit=40-len(response_fields)):
            response_fields.append({'code':str(response.get('status','')),**field})
        if len(response_fields)>=40:break
    return {
        'parameters': [{'name': p.get('name'), 'in': p.get('in')} for p in (payload.get('parameters') or [])[:40] if isinstance(p, dict) and p.get('name')],
        'request_fields': schema_fields(schema),
        'response_fields': response_fields,
        'responses': [{'code': str(code)} for code in (payload.get('responses') or [])[:40]],
        'example_explanations': [{'index': i, 'status': ex.get('status')} for i, ex in enumerate((payload.get('examples') or [])[:3])],
        'observations': [{'index': i, **fact} for i, fact in enumerate((payload.get('observed_facts') or [])[:20])],
    }


def reference_targets(payload):
    return {section: [{'ref': PREFIXES[section]+str(i), **target} for i, target in enumerate(rows)]
            for section, rows in targets(payload).items()}


def normalized_text(value):
    if not isinstance(value, str): return '', 'schema_mismatch'
    if any(unicodedata.category(c)=='Cs' for c in value):return '', 'invalid_unicode'
    value = unicodedata.normalize('NFC', value)
    # Сохраняем математические операторы и обобщённые типы. Средства отображения экранируют весь текст.
    value = ''.join(c for c in value if unicodedata.category(c) != 'Cc' or c in '\n\r\t')
    value = ''.join(c for c in value if c not in '\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\ufeff')
    value = plain_prose(' '.join(value.split())).strip()
    # Распознаём только явные заполнители документации; не ослабляем политику сохранения.
    probe = re.sub(r'(?i)(?<![\w.+-])(?:user|name|email|test)@example\.(?:com|org|net)(?![.\w@+-])', '', value)
    probe = re.sub(r'(?i)\b(?:bearer|basic|password\s*[:=]|api[_ -]?key\s*[:=]|access[_ -]?token\s*[:=]|secret\s*[:=])\s*(?:<(?:(?:api[_-]?)?token|api[_-]?key|password|secret|credentials)>|\$\{(?:API_TOKEN|API_KEY|ACCESS_TOKEN|PASSWORD)\}|YOUR_(?:API_KEY|TOKEN|PASSWORD)|\[REDACTED\]|\*{3,})(?![\w-])', '', probe)
    if sensitive_value(probe): return '', 'sensitive_description'
    # Активная разметка отклоняется, а не выполняется. Допускаются буквальные аргументы типов и XML
    # заполнители полей; вывод HTML и Markdown экранирует текст.
    if re.search(r'(?i)(?<![\w])<\s*/?\s*(?:html|script|iframe|object|embed|svg|img|style|link|meta|form|body|head)(?=[\s/>])|<\s*!|<[^<>]+\s+on[a-z]+\s*=', value):return '', 'unsafe_markup'
    if not value:return '', 'empty_description'
    return value, None


def clean_text(value, limit=650):
    value,reason=normalized_text(value)
    return value[:limit].strip() if not reason else '' 


class OutputError(ValueError):
    """Только фиксированная диагностика без текста провайдера и путей валидации."""
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


def compact_response_schema():
    return {'name': 'folio_method_description', 'schema': {'type': 'object',
            'properties': {'description': {'type': 'string'}},
            'required': ['description'], 'additionalProperties': False}}


def decode_output(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise OutputError('empty_content')
    if len(raw.encode('utf-8')) > 64000:
        raise OutputError('oversize_content')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise OutputError('duplicate_key')
            result[key] = value
        return result
    try:
        value = raw.strip().lstrip('\ufeff').strip()
        fence = re.fullmatch(r'```(?:json)?\s*\n(.*?)\n```', value, flags=re.I|re.S)
        if fence: value = fence.group(1).strip()
        def invalid_constant(_): raise OutputError('invalid_json')
        decoded=json.loads(value, object_pairs_hook=unique, parse_constant=invalid_constant)
        if isinstance(decoded,str) and decoded.lstrip().startswith('{'):
            decoded=json.loads(decoded, object_pairs_hook=unique, parse_constant=invalid_constant)
        return decoded
    except OutputError:
        raise
    except (ValueError, RecursionError, TypeError):
        raise OutputError('invalid_json') from None


def checked_description(value):
    if not isinstance(value, str) or not value.strip():
        raise OutputError('empty_description')
    description,reason=normalized_text(value)
    if reason:raise OutputError(reason)
    return description[:900].strip()


def parse_compact_output(obj):
    if not isinstance(obj,dict) or 'description' not in obj or not isinstance(obj['description'],str):
        raise OutputError('schema_mismatch')
    return checked_description(obj['description'])


def parse_plain_output(raw):
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > 64000:
        raise OutputError('invalid_text')
    value = raw.strip().lstrip('\ufeff').strip()
    if value.startswith('```'):
        fence=re.fullmatch(r'```(?:json|text|plaintext|markdown)?\s*\n(.*?)\n```',value,flags=re.I|re.S)
        if not fence:raise OutputError('invalid_text')
        value=fence.group(1).strip()
    if re.match(r'^\{\s*["}]|^\[\s*[\[{"]',value):
        return parse_compact_output(decode_output(value))
    return checked_description(value)


def parse_output(raw, payload):
    """Сохраняем корректное основное описание и только ограниченные проверенные дополнительные записи.

    Схема провайдера остаётся строгой. Локальный разбор допускает отсутствующие или некорректные
    необязательные разделы, не доверяя неизвестным именам и значениям.
    """
    obj = decode_output(raw)
    description = parse_compact_output(obj)
    references = payload.get('editorial_targets') or reference_targets(payload)
    result = {}
    for section in SECTIONS:
        allowed = {t['ref']: t for t in references[section]}
        selected = {}
        rows=obj.get(section,[])
        if not isinstance(rows,list):rows=[]
        for row in rows[:100]:
            if not isinstance(row,dict) or not isinstance(row.get('ref'),str):continue
            ref = row['ref']; text = clean_text(row.get('description'))
            if ref in allowed and ref not in selected and text:
                selected[ref] = text
        result[section] = [{'ref': ref, 'description': selected[ref]} for ref in allowed if ref in selected]
    return description, result, clean_text(obj.get('api_overview'), 1200) if payload.get('api_context') else ''


def resolved_enrichment(payload, structured):
    """Восстанавливаем доверенные метки отображения из отправленного контекста, а не из ответа модели."""
    if not isinstance(structured, dict): return {}
    # Повторно проверяем кешированные данные и контрольные точки, как и новый ответ.
    references = reference_targets(payload)
    result = {}
    for section in SECTIONS:
        rows = structured.get(section, [])
        if not isinstance(rows, list): continue
        allowed = {t['ref']: t for t in references[section]}
        seen = set(); output = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('ref'), str): continue
            ref = row['ref']; description = clean_text(row.get('description'))
            if ref in allowed and ref not in seen and description:
                seen.add(ref); output.append({**allowed[ref], 'description': description})
        result[section] = output
    return result

# Фильтрует конфиденциальные данные и восстанавливает безопасные редакционные пояснения.
"""Общие правила для публичной документации и переносимого OpenAPI."""
import json
from concurrent.futures import ThreadPoolExecutor
from .ai import enrichment_for_endpoint
from .ai_structure import clean_text
from .body_policy import sensitive_key, sensitive_value
from .secret_guard import credentials, contains

# Словари контракта могут иметь произвольные имена полей (properties, schemas, paths).
# Сохраняем эти имена, но исключаем значения примеров и расширения из публичного представления.
_MAPS={'properties','patternProperties','schemas','$defs','definitions','paths','responses','headers','parameters','requestBodies','securitySchemes','content','callbacks','webhooks'}
_SAMPLES={'example','examples','default','externalValue','const'}

def public_contract(value, *, name_map=False, private=False):
    if isinstance(value,dict):
        private = private or any(value.get(k) is True for k in ('x-sensitive','x-secret','x-private','x-confidential','x-personal-data')) or value.get('format') in ('password','email','ipv4','ipv6')
        result={}
        for key,child in value.items():
            if not name_map and (key in _SAMPLES or str(key).startswith('x-') or (private and key=='enum')):
                continue
            if name_map and sensitive_key(key):
                result[key]=public_contract(child,private=True)
            elif key=='enum' and isinstance(child,list) and any(sensitive_value(x) for x in child):
                continue
            else:
                result[key]=public_contract(child,name_map=not name_map and key in _MAPS,private=private)
        return result
    if isinstance(value,list):return [public_contract(item,private=private) for item in value]
    if isinstance(value,str) and sensitive_value(value):return '[REDACTED]'
    return value


def _private_literals(value):
    # Не переносим текстовые значения примеров в публичные пояснения.
    if isinstance(value, dict):
        for child in value.values():
            yield from _private_literals(child)
    elif isinstance(value, list):
        for child in value:
            yield from _private_literals(child)
    elif isinstance(value, str) and len(value.strip()) >= 3:
        yield value.strip().casefold()
    elif type(value) in (int, float) and len(str(value)) >= 4:
        yield str(value)


def _contract_samples(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in _SAMPLES:
                yield from _private_literals(child)
            else:
                yield from _contract_samples(child)
    elif isinstance(value, list):
        for child in value:
            yield from _contract_samples(child)


def _restore_editorial(cfg, files, doc, raw_spec, run):
    # Используем контрольные точки именно опубликованной генерации, включая старые задания.
    # Ссылки ref разрешаем по исходному снимку: сокращение контекста могло изменить их номера.
    keys=run.get('result_keys') or []
    snapshot_key=run.get('_snapshot_key')
    if not keys or not snapshot_key:
        return
    try:
        original=json.loads(files.get(snapshot_key))['doc']['endpoints']
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return
    if len(original)!=len(keys):
        return
    protected=credentials(cfg)
    literals=set(_contract_samples(raw_spec))
    for ep in original:
        literals.update(_private_literals([ex.get(k) for ex in ep.get('examples',[]) for k in ('request','response')]))
    def safe(value, limit=650):
        text=clean_text(value,limit)
        if not text or contains(text,protected) or any(v in text.casefold() for v in literals):
            return ''
        return text
    def load(key):
        try:
            value=json.loads(files.get(key))
            return value if isinstance(value,dict) else {}
        except (FileNotFoundError, ValueError, TypeError):
            return {}
    public_by_route={(ep['method'],ep['path']):ep for ep in doc['endpoints']}
    # Параллельное чтение небольших объектов сокращает задержку публичного запроса.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for old, value in zip(original,pool.map(load,keys)):
            ep=public_by_route.get((old['method'],old['path']))
            if ep is None or value.get('source')!='yandexgpt':
                continue
            description=safe(value.get('description'),900)
            if description:
                ep.update(description=description,description_source='yandexgpt')
            if old.get('_api_overview_context'):
                overview=safe(value.get('api_overview'),1200)
                if overview:doc['ai_overview_text']=overview
            enrichment=enrichment_for_endpoint(old,value.get('enrichment'))
            # Не переносим пояснения реальных примеров и наблюдений по журналам.
            # Метки берём из публичного контракта, а не из приватного снимка.
            from .ai import description_input
            from .ai_structure import reference_targets
            targets=reference_targets(description_input(ep))
            allowed={
                'parameters':('name','in'), 'request_fields':('path',),
                'responses':('code',), 'response_fields':('code','path')
            }
            clean={}
            for section, fields in allowed.items():
                rows={tuple(row.get(k) for k in fields):row for row in targets[section]}
                clean[section]=[]
                for row in enrichment.get(section,[]):
                    target=rows.get(tuple(row.get(k) for k in fields))
                    text=safe(row.get('description'))
                    if target and text:
                        clean[section].append({**target,'description':text})
            ep['ai_enrichment']=clean



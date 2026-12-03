# Объединяет OpenAPI, журналы и пояснения модели в готовую документацию.
"""Построение документации по спецификации, логам и текстовым описаниям AI Studio."""
import json
from .ai import enrichment_for_endpoint, attach_overview_context
from .ai_structure import observed_facts, clean_text
from .text import clean_document_prose
import uuid
import logging
import hashlib
from datetime import datetime, timezone
from collections import Counter
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pathlib import Path
from .analyzer import parse_spec,calculate,utcnow

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / 'templates'

# Все показатели для HTML рассчитываются только из зарегистрированных логов.

def decorate_for_view(doc, ai_enabled):
    total = doc['total_requests']
    errors = sum(e['errors'] for e in doc['endpoints'])
    doc['error_requests'] = errors
    doc['successful_requests'] = total - errors
    doc['error_pct'] = round(errors * 100 / total, 1) if total else 0
    doc['success_pct'] = round((total - errors) * 100 / total, 1) if total else 0
    doc['ai_enabled'] = ai_enabled and any(ep.get('description_source') == 'yandexgpt' for ep in doc['endpoints'])
    ai_count = sum(ep.get('description_source') == 'yandexgpt' for ep in doc['endpoints'])
    sources = []
    if doc.get('imported_documentation'):
        sources.append('Пояснения импортированы из OpenAPI Folio; их происхождение не проверено.')
    elif ai_count:
        sources.append('Источник описаний: OpenAPI и YandexGPT.')
        if ai_count < len(doc['endpoints']):
            sources.append(f'Методов с исходным описанием OpenAPI: {len(doc["endpoints"])-ai_count}.')
    else:
        sources.append('Источник описаний: OpenAPI.')
    if doc.get('ai_failures'):
        sources.append(f'Ошибок получения описания от модели: {doc["ai_failures"]}. Использован OpenAPI.')
    if total:
        sources.append('Статистика и реальные примеры получены из HTTP-журналов.')
    doc['source_note'] = ' '.join(sources)
    doc['generated_display'] = datetime.fromisoformat(doc['generated_at']).astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')
    method_counts = Counter()
    status_counts = Counter()
    for i, ep in enumerate(doc['endpoints']):
        ep['anchor'] = f'endpoint-{i+1}'
        method_counts[ep['method']] += ep['count']
        status_counts.update({str(code): count for code, count in ep['status_counts'].items()})
    doc['method_breakdown'] = [
        {'method': method, 'count': count, 'pct': round(count*100/total, 1) if total else 0,
         'color': '#156b52'}
        for method, count in sorted(method_counts.items(), key=lambda x: (-x[1], x[0])) if count > 0
    ]
    from http import HTTPStatus
    def title(code):
        try:
            return str(code) + ' ' + HTTPStatus(int(code)).phrase
        except ValueError:
            return str(code)
    doc['status_breakdown'] = [
        {'label': title(code), 'count': count, 'pct': round(count*100/total,1) if total else 0,
         'color': '#41b76b' if int(code)<300 else '#598afb' if int(code)<400
         else '#f0bb4c' if int(code)<500 else '#eb6b69'}
        for code, count in sorted(status_counts.items(), key=lambda x: int(x[0]))
    ]
    from .contract import decorate_contract
    return decorate_contract(doc)

def prepare_editorial_view(doc):
    # Не смешиваем текст ИИ с определяющими контракт полями OpenAPI.
    def norm(value):
        return ' '.join(str(value or '').split()).casefold().rstrip('.')
    overview = doc.get('ai_overview_text')
    doc['display_ai_overview'] = overview if norm(overview) != norm(doc.get('description')) else ''
    for ep in doc['endpoints']:
        ep['observations']=observed_facts(ep)
        enrichment=ep.get('ai_enrichment') or {}
        ep['ai_parameters']={str(i): next((r['description'] for r in enrichment.get('parameters',[]) if r['in']==p.get('in') and r['name']==p.get('name')), '') for i,p in enumerate(ep.get('parameters',[]))}
        ep['ai_fields']={p['name']:p['description'] for p in enrichment.get('request_fields',[]) if not p.get('nested')}
        ep['ai_nested_fields']=[p for p in enrichment.get('request_fields',[]) if p.get('nested')]
        ep['ai_response_fields']=enrichment.get('response_fields',[])
        ep['ai_responses']={p['code']:p['description'] for p in enrichment.get('responses',[])}
        # Убираем почти идентичные короткие перефразирования ИИ, сохраняя самостоятельные пояснения.
        import re
        for response in ep.get('response_details',[]):
            code=response['status'];original=norm(response.get('description'));extra=norm(ep['ai_responses'].get(code))
            words=lambda value:{w[:5] for w in re.findall(r'\w+',value) if len(w)>3}
            a,b=words(original),words(extra)
            if original and extra and (original==extra or (len(b)<=len(a)+3 and a and len(a&b)/len(a)>=.8 and len(a&b)/max(1,len(b))>=.5)):
                ep['ai_responses'].pop(code,None)
        ep['ai_examples']={p['index']:p['description'] for p in enrichment.get('example_explanations',[])}
        ep['ai_observations']={p['index']:p['description'] for p in enrichment.get('observations',[])}
    return doc


def render_html(doc, ai_label, *, preview=False):
    clean_document_prose(doc)
    env=Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)),autoescape=select_autoescape(['html']))
    # Jinja по-прежнему экранирует специальные символы HTML; кириллица остаётся читаемой.
    env.policies['json.dumps_kwargs']={'sort_keys':True,'ensure_ascii':False}
    decorate_for_view(doc, ai_label == 'YandexGPT')
    prepare_editorial_view(doc)
    def ru_plural(n,one,few,many):
        n=abs(int(n));return one if n%10==1 and n%100!=11 else few if 2<=n%10<=4 and not 12<=n%100<=14 else many
    env.globals['ru_plural']=ru_plural
    return env.get_template('documentation.html').render(doc=doc,ai_label=ai_label,preview=preview)

def render_markdown(doc):
    from .markdown_export import render
    clean_document_prose(doc)
    decorate_for_view(doc, True)
    prepare_editorial_view(doc)
    return render(doc)

def build_documentation(store,artifacts,describer,*,require_ai=False):
    if require_ai and not describer.enabled:
        raise ValueError("YandexGPT не настроен")
    raw=artifacts.get('openapi/products.yaml')
    spec=parse_spec(raw)
    logs=store.list_logs()
    doc=calculate(spec,logs)
    warnings=[]
    attach_overview_context(doc)
    for ep in doc['endpoints']:
        try:
            if hasattr(describer,'describe_metered'):
                result=describer.describe_metered(ep);text,source=result['description'],result['source']
                if result.get('enrichment'):ep['ai_enrichment']=enrichment_for_endpoint(ep,result['enrichment'])
                if ep.get('_api_overview_context') and result.get('api_overview'):doc['ai_overview_text']=clean_text(result['api_overview'],1200)
            else:text,source=describer.describe(ep)
        except Exception as exc:
            logging.warning('AI description unavailable (%s)', type(exc).__name__)
            text,source=ep['summary'],'openapi'
            warnings.append(ep['key'])
        if require_ai and (source!='yandexgpt' or not text.strip()):
            raise RuntimeError('YandexGPT did not produce a description; previous document retained')
        ep.pop('_api_overview_context',None)
        ep['description']=text
        ep['description_source']=source
    doc['ai_failures']=len(warnings)
    ai_count=sum(ep['description_source']=='yandexgpt' for ep in doc['endpoints'])
    ai_mode='mixed' if ai_count and warnings else 'yandexgpt' if ai_count else 'fallback' if warnings else 'off'
    ai_label='YandexGPT' if describer.enabled else 'Без ИИ (режим локального тестирования)'
    html=render_html(doc,ai_label)
    markdown=render_markdown(doc)
    run_id=uuid.uuid4().hex
    html_key=f'runs/{run_id}.html'
    artifacts.put(html_key,html,'text/html; charset=utf-8')
    artifacts.put(f'runs/{run_id}.json', json.dumps({
        'run_id':run_id, 'version':doc['version'], 'generated_at':doc['generated_at'],
        'spec_sha256':hashlib.sha256(raw).hexdigest(), 'ai_mode':ai_mode,
        'ai_failures':len(warnings), 'log_ids':[row['request_id'] for row in logs],
        'sample_limit':doc['sample_limit'], 'possibly_truncated':doc['possibly_truncated']
    }, ensure_ascii=False), 'application/json; charset=utf-8')
    artifacts.put('generated/latest.html',html,'text/html; charset=utf-8')
    artifacts.put('generated/latest.md',markdown,'text/markdown; charset=utf-8')
    # Снимок статистики, в том числе для DataLens.
    store.add_stats(doc['endpoints'],doc['generated_at'])
    store.add_run({'run_id':run_id,'created_at':doc['generated_at'],
                   'version':doc['version'],'object_key':html_key,
                   'status':'done','ai_mode':ai_mode})
    return {'run_id':run_id,'version':doc['version'], 'endpoints':len(doc['endpoints']),
            'requests':doc['total_requests'], 'ai_mode':ai_mode, 'ai_failures':len(warnings),
            'html_key':'generated/latest.html','markdown_key':'generated/latest.md'}

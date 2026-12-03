# Формирует самостоятельный Markdown-документ.
"""Самостоятельное формирование Markdown. В разметке выводится только текст и заведомо безопасные ссылки."""
import json
import re
from html import escape
from .text import plain_prose


def prose(value):
    if value is None:
        return ''
    text = escape(plain_prose(str(value)), quote=False)
    # Экранируем недоверенный Markdown, включая вложенные ссылки, HTML и маркеры списков.
    text = re.sub(r'([\\`*_\[\]{}#!|~])', r'\\\1', text)
    text = re.sub(r'(?m)^(\s*)([-+])(?=\s|$)', r'\1\\\2', text)
    text = re.sub(r'(?m)^(\s*\d+)([.)])(?=\s)', r'\1\\\2', text)
    text = re.sub(r'(?m)^( {0,3})(-{3,}|={3,})(\s*)$', r'\1\\\2\3', text)
    return text


def inline(value):
    # Идентификаторы не являются обычным текстом. Не меняем пунктуацию в путях и именах полей.
    value = str(value).replace('\r', ' ').replace('\n', ' ')
    # GFM считает вертикальные черты разделителями даже внутри кода. Используем HTML-сущность вне кода
    # для таких необычных идентификаторов, сохраняя отображаемый символ.
    if '|' in value:
        return re.sub(r'([\\`*_\[\]{}#!~])', r'\\\1', escape(value, quote=False)).replace('|', '&#124;')
    ticks = '`' * (max((len(m) for m in re.findall(r'`+', value)), default=0) + 1)
    pad = ' ' if value.startswith(('`', ' ')) or value.endswith(('`', ' ')) else ''
    return f'{ticks}{pad}{value}{pad}{ticks}'


def fence(value, language='json'):
    text = json.dumps(value, ensure_ascii=False, indent=2) if language == 'json' else str(value)
    ticks = '`' * max(3, max((len(m) + 1 for m in re.findall(r'`+', text)), default=3))
    return f'{ticks}{language}\n{text}\n{ticks}'


def table(headers, rows):
    def cell(v):
        return str(v).replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ')
    return '\n'.join(['| ' + ' | '.join(headers) + ' |',
                      '| ' + ' | '.join('---' for _ in headers) + ' |',
                      *['| ' + ' | '.join(cell(v) for v in row) + ' |' for row in rows]])


def description(*values):
    seen = set(); result = []
    for value in values:
        if not value:
            continue
        key = ' '.join(str(value).split()).casefold().rstrip('.')
        if key not in seen:
            seen.add(key); result.append(prose(value))
    return '\n\n'.join(result)


def render(doc):
    out = [f'# {prose(" ".join(str(doc["title"]).splitlines()))}', f'Версия: {prose(doc["version"])}\n\nДата генерации: {prose(doc["generated_display"])}']
    def add(value):
        if value: out.append(value)
    def heading(level, value): add('#' * level + ' ' + value)
    def external(value):
        if isinstance(value, dict):
            add(prose(value.get('description')))
            if value.get('url'): add(inline(value['url']))
    def server_rows(servers):
        for server in servers:
            add(inline(server['url']) + ('\n\n' + prose(server['description']) if server.get('description') else ''))
            add(prose(server.get('name')))
            if server.get('template'): add('Шаблон: ' + inline(server['template']))
            for name, var in server.get('variables', {}).items():
                if not isinstance(var, dict): continue
                add('Переменная ' + inline(name) + ': ' + prose(var.get('description')))
                if 'default' in var: add('По умолчанию: ' + inline(var['default']))
                if var.get('enum'): add('Варианты: ' + ', '.join(inline(v) for v in var['enum']))
            if server.get('variants'): add('Другие адреса: ' + ', '.join(inline(v) for v in server['variants']))
    def media(info, level):
        # alternatives уже включает основное представление. Не повторяем его.
        alternatives = info.get('alternatives') or [info]
        for variant in alternatives:
            heading(level, inline(variant.get('content_type','Не указан')))
            add(prose(variant.get('description')))
            if 'schema' in variant:
                add('Схема данных:'); add(fence(variant['schema']))
            if 'example' in variant:
                add('Пример из OpenAPI (не реальный запрос):'); add(fence(variant['example']))
            if variant.get('examples'):
                add('Именованные примеры из OpenAPI:'); add(fence(variant['examples']))
            extra = {k:variant[k] for k in ('encoding','itemSchema','prefixEncoding','itemEncoding','schemaEncoding') if k in variant}
            if extra: add('Дополнительные сведения о формате:'); add(fence(extra))
    add(prose(doc.get('display_ai_overview') or doc.get('description')))
    if doc.get('base_url'): add('Адрес API: ' + inline(doc['base_url']))
    if doc.get('imported_documentation'):add('Документация восстановлена из OpenAPI Folio. Происхождение пояснений не проверено.')
    if doc.get('historical_requests'):
        heading(2,'Историческая статистика');add('Импортированный снимок. Не учитывается в текущем журнале и статистике проекта.')
        add(table(['Метод','Запросы','Ошибки','Среднее, мс','Примеры статусов'],[(inline(e['method']+' '+e['path']),e['historical_statistics']['count'],e['historical_statistics']['errors'],e['historical_statistics']['avg_ms'],', '.join(map(str,e['historical_example_statuses']))) for e in doc['endpoints'] if e.get('historical_statistics',{}).get('count')]))
        for ep in doc['endpoints']:
            for observation in ep.get('historical_observations',[]):add(inline(ep['method']+' '+ep['path'])+': '+prose(observation['text']))
    info = doc.get('metadata', {})
    if info.get('summary') and info['summary'] not in (doc.get('description'),doc.get('ai_overview_text')): add(prose(info['summary']))
    if doc['endpoints'] or doc.get('schemas') or doc['total_requests']:
        heading(2,'Содержание')
        links = [f'- [{prose(e["method"]+" "+e["path"])}](#{e["anchor"]})' for e in doc['endpoints']]
        if doc.get('schemas'): links.append('- [Схемы данных](#data-schemas)')
        if doc['total_requests']: links.append('- [Статистика использования API](#api-statistics)')
        add('\n'.join(links))
    for key,label in (('display_warnings','Замечания к спецификации'),('display_notes','Особенности контракта')):
        if doc[key]: heading(2,label);add('\n'.join('- '+prose(v) for v in doc[key]))
    if doc.get('display_ai_overview') and doc.get('description'):
        heading(2,'Исходное описание OpenAPI');add(prose(doc['description']))
    for key,label in (('contact','Контакты'),('license','Лицензия'),('termsOfService','Условия использования')):
        value=info.get(key)
        if isinstance(value,dict): add(label+': '+', '.join(prose(v) for v in value.values() if v is not None and v!=''))
        elif value: add(label+': '+prose(value))
    if doc.get('json_schema_dialect'):add('Диалект JSON Schema: '+inline(doc['json_schema_dialect']))
    if doc['display_servers']:heading(2,'Серверы OpenAPI');server_rows(doc['display_servers'])
    if doc.get('tags'):
        heading(2,'Группы методов')
        for tag in doc['tags']:
            if isinstance(tag,dict):
                heading(3,prose(tag.get('name','')));add(prose(tag.get('description')));external(tag.get('externalDocs'))
    if doc.get('external_docs'):heading(2,'Внешняя документация');external(doc['external_docs'])
    if doc.get('webhooks'):
        heading(2,'Webhooks');add('Обратные вызовы описаны в спецификации, Folio их не выполняет.')
        for name,hook in doc['webhooks'].items():heading(3,inline(name));add(fence(hook))
    for ep in doc['endpoints']:
        add(f'<a id="{ep["anchor"]}"></a>')
        heading(2,ep['method']+' '+inline(ep['path']))
        if doc.get('ai_failures') and ep.get('description_source')=='openapi':add('Источник описания: OpenAPI.')
        add(description(ep.get('summary'),ep.get('description'),ep.get('contract_description')))
        if ep.get('deprecated'): add('Устаревший метод. Проверьте замену.')
        if ep.get('tags'): add('Группы: '+', '.join(prose(t) for t in ep['tags']))
        if ep.get('operation_id'):add('Идентификатор операции: '+inline(ep['operation_id']))
        add(description(ep.get('path_summary'),ep.get('path_description')))
        if ep.get('external_docs'):heading(3,'Внешняя документация');external(ep['external_docs'])
        if ep.get('display_servers'):heading(3,'Серверы метода');server_rows(ep['display_servers'])
        heading(3,'Авторизация');add(prose(ep['auth_text']))
        for option in ep.get('security_options',[]):
            for item in option:
                if any(item.get(k) for k in ('flows','openIdConnectUrl','description','bearerFormat')):
                    add(inline(item.get('id','')));add(prose(item.get('description')))
                    if item.get('bearerFormat'):add('Формат токена: '+inline(item['bearerFormat']))
                    if item.get('openIdConnectUrl'):add(inline(item['openIdConnectUrl']))
                    if item.get('flows'):add(fence(item['flows']))
        if ep['parameters']:
            heading(3,'Параметры запроса')
            add(table(['Имя','Расположение','Тип','Обязательный','Описание'],[
                (inline(p['name']),prose(p['in']),prose(p.get('type') or 'Не указан'),'Да' if p['required'] else 'Нет',description(p.get('description'),ep['ai_parameters'].get(str(i)))) for i,p in enumerate(ep['parameters'])]))
            # Сохраняем подробные ограничения схемы, примеры и сериализацию без
            # повторения всей внутренней записи параметра или заполнителей null.
            for p in ep['parameters']:
                details={k:p[k] for k in ('style','explode','example','examples','deprecated','allowReserved','allowEmptyValue') if p.get(k) is not None}
                schema=p.get('schema',{})
                if schema or details or p.get('content'):
                    heading(4,inline(p['name'])+' ('+prose(p['in'])+')')
                    if schema is not None and schema != {}:add('Схема параметра:');add(fence(schema))
                    if details:add('Сериализация и примеры:');add(fence(details))
                    if p.get('content'):media(p['content'],5)
        req=ep.get('request_details')
        if req:
            heading(3,'Тело запроса');add('Тело запроса: '+('обязательное.' if req.get('required') else 'необязательное.'));add(prose(req.get('description')))
            schema=req.get('schema')
            if isinstance(schema,dict) and isinstance(schema.get('properties'),dict):
                add(table(['Поле','Тип','Обязательное','Описание'],[
                    (inline(name),prose(field.get('type','Не указан')) if isinstance(field,dict) else 'Не указан','Да' if name in schema.get('required',[]) else 'Нет',description(field.get('description') if isinstance(field,dict) else '',ep['ai_fields'].get(name))) for name,field in schema['properties'].items()]))
            media(req,4)
            if ep['ai_nested_fields']:
                heading(4,'Вложенные поля запроса');add(table(['Путь','Описание'],[(inline(f['path']),prose(f['description'])) for f in ep['ai_nested_fields']]))
        heading(3,'Ответы по OpenAPI')
        if ep.get('response_details'):
            add(table(['Статус','Описание','Тело ответа'],[(inline(r['status']),description(r.get('description'),ep['ai_responses'].get(r['status'])),'Есть схема' if r.get('body') else 'Не описано') for r in ep['response_details']]))
            for response in ep['response_details']:
                if response.get('body') or response.get('headers') or response.get('links'):
                    heading(4,'Ответ '+inline(response['status']))
                    if response.get('body'):media(response['body'],5)
                    for key,label in (('headers','Заголовки ответа'),('links','Связанные операции')):
                        if response.get(key):add(label+':');add(fence(response[key]))
        else:add('Ответы не указаны.')
        if ep.get('ai_context_compacted'):add('Контекст для пояснений сокращён. Сведения из OpenAPI сохранены.')
        if ep['ai_response_fields']:
            heading(3,'Поля ответов');add(table(['HTTP','Путь','Описание'],[(inline(f['code']),inline(f['path']),prose(f['description'])) for f in ep['ai_response_fields']]))
        if ep.get('callbacks'):heading(3,'Callbacks');add('Описание обратных вызовов, Folio их не выполняет.');add(fence(ep['callbacks']))
        heading(3,'Шаблон вызова curl');add('Подставьте свои данные; запрос не выполнялся.'+(' api.example.com обозначает условный адрес.' if 'https://api.example.com' in ep['curl'] else ''));add(fence(ep['curl'],'sh'))
        if ep.get('request_body_template') is not None and '@request-body.json' in ep['curl']:
            add('Сохраните шаблон в request-body.json и замените значения по схеме. Это не проверенный запрос.');add(fence(ep['request_body_template']))
        heading(3,'Реальные примеры')
        for i,example in enumerate(ep['examples']):
            heading(4,'Фактический HTTP '+str(example['status'])+', пример '+str(i+1))
            if example.get('validation') not in (None,'valid'):add('Соответствие контракта не подтверждено полностью.')
            if example.get('request') is not None:
                add('Пример запроса ('+prose(ep['method']+' '+ep['path'])+'):');add(fence(example['request']))
            add('Пример ответа HTTP '+str(example['status'])+':')
            if str(example['status'])=='204':add('Тело ответа отсутствует.')
            elif example.get('response') is None:add('Зафиксирован только HTTP-статус.')
            else:add(fence(example['response']))
            add(prose(ep['ai_examples'].get(i)))
        if not ep['examples']:add('Реальные примеры пока отсутствуют.')
        if ep['observations']:
            heading(3,'Наблюдения по журналу')
            for i,fact in enumerate(ep['observations']):add(description(fact['text'],ep['ai_observations'].get(i)))
        if ep['count']:
            heading(3,'Статистика метода')
            add(f'Вызовов: {ep["count"]}. Ошибок: {ep["errors"]} ({ep["error_pct"]}%). Среднее время: {ep["avg_ms"]} мс.')
            if ep['status_counts']:add(table(['HTTP-статус','Количество'],[(inline(k),v) for k,v in ep['status_counts'].items()]))
    if doc.get('schemas'):
        add('<a id="data-schemas"></a>');heading(2,'Схемы данных')
        for name,schema in sorted(doc['schemas'].items()):heading(3,inline(name));add(fence(schema))
    if doc.get('unknown_routes'):
        heading(2,'Запросы вне OpenAPI');add('До 100 записей. OpenAPI не изменяется автоматически.')
        add(table(['Метод','Путь','Статус'],[(inline(r['method']),inline(r['path']),r['status']) for r in doc['unknown_routes']]))
    if doc['total_requests']:
        add('<a id="api-statistics"></a>');heading(2,'Статистика использования API')
        add(table(['Показатель','Значение'],[('Запросов в выборке',doc['total_requests']),('Успешных',f'{doc["successful_requests"]} ({doc["success_pct"]}%)'),('Ошибок',f'{doc["error_requests"]} ({doc["error_pct"]}%)')]))
        if doc['method_breakdown']:heading(3,'Запросы по методам');add(table(['Метод','Количество','Доля'],[(r['method'],r['count'],f'{r["pct"]}%') for r in doc['method_breakdown']]))
        if doc['status_breakdown']:heading(3,'Коды ответов');add(table(['Статус','Количество','Доля'],[(prose(r['label']),r['count'],f'{r["pct"]}%') for r in doc['status_breakdown']]))
        if doc.get('possibly_truncated'):add(f'Статистика по последним {doc["sample_limit"]} записям.')
    add('---');add('Документация создана в Folio. '+prose(doc['source_note']))
    return '\n\n'.join(out)+'\n'

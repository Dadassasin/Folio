# Экспортирует переносимую документацию OpenAPI и восстанавливает её без обращения к модели.
"""Исходный контракт и переносимый редакционный слой хранятся раздельно."""
import hashlib
import json
import math
import re
import uuid
from datetime import datetime
import yaml
from .analyzer import parse_spec, calculate, utcnow
from .ai_structure import clean_text, observed_facts, reference_targets
from .ai import description_input
from .secret_guard import credentials, reject, contains
from .project_access import APIError, settings_fingerprint
from .openapi_import import load_document
from .spec_tree import validate_tree

FORMAT = 'folio-documentation'
VERSION = 1
SECTIONS = {'parameters': ('name','in'), 'responses': ('code',),
            'request_fields': ('path',), 'response_fields': ('code','path')}
MAX_SIZE = 2_000_000


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode('utf-8')


def clone(value):
    return json.loads(encoded(value))


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def date(value):
    if not isinstance(value,str) or len(value)>40:raise ValueError('Некорректная дата документации Folio')
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if parsed.tzinfo is None:raise ValueError('Дата документации Folio должна содержать часовой пояс')
    return value


def historical(ep):
    counts=ep.get('status_counts',{})
    result={str(k):v for k,v in counts.items() if re.fullmatch('[1-5][0-9]{2}',str(k)) and type(v) is int and 0<v<=3000}
    total=sum(result.values())
    if total>3000:raise ValueError('Некорректная историческая статистика Folio')
    avg=ep.get('avg_ms',0)
    if type(avg) not in (int,float) or not math.isfinite(avg) or not 0<=avg<=1e12:raise ValueError('Некорректная историческая задержка Folio')
    return {'count':total,'errors':sum(v for k,v in result.items() if int(k)>=400),'avg_ms':round(avg,2),'status_counts':result}


def portable_rows(doc, snapshot=None):
    # Переносим только безопасные редакционные пояснения и агрегаты, без тел журналов.
    old={(ep['method'],ep['path']):ep for ep in (snapshot or {}).get('endpoints',[])}
    result=[]
    for ep in doc['endpoints']:
        source=old.get((ep['method'],ep['path']),{})
        stats=historical(source)
        codes=[]
        for ex in source.get('examples',[]):
            status=ex.get('status')
            if type(status) is int and str(status) in stats['status_counts'] and status not in codes:codes.append(status)
        observed=source.get('observed_status_counts',{})
        observed={str(k):v for k,v in observed.items() if str(k) in stats['status_counts'] and type(v) is int and 0<v<=stats['status_counts'][str(k)]}
        row={'method':ep['method'],'path':ep['path'],'historical':stats,'observed_status_counts':observed,'example_statuses':codes[:3]}
        if ep.get('description_source')=='yandexgpt':row['description']=ep['description']
        if ep.get('ai_enrichment'):row['editorial']=ep['ai_enrichment']
        result.append(row)
    return result


def _rows(doc, layer):
    """Проверяем ссылки по фактическому контракту, а не по произвольным метаданным файла."""
    if not isinstance(layer,dict) or layer.get('format')!=FORMAT or type(layer.get('format-version')) is not int or layer['format-version']!=VERSION:
        raise ValueError('Неподдерживаемый формат документации Folio')
    rows=layer.get('methods')
    if not isinstance(rows,list) or len(rows)!=len(doc['endpoints']):raise ValueError('Неполный список методов документации Folio')
    by_route={(ep['method'],ep['path']):ep for ep in doc['endpoints']}
    seen=set(); result=[]
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('method'),str) or not isinstance(row.get('path'),str):raise ValueError('Некорректный метод документации Folio')
        route=(row['method'],row['path']);ep=by_route.get(route)
        if ep is None or route in seen:raise ValueError('Метод документации Folio не соответствует контракту')
        seen.add(route)
        stats=row.get('historical',{})
        if not isinstance(stats,dict) or not isinstance(stats.get('status_counts'),dict):raise ValueError('Некорректная историческая статистика Folio')
        clean_stats=historical(stats)
        if clean_stats!=stats:raise ValueError('Некорректная историческая статистика Folio')
        statuses=row.get('example_statuses',[])
        if not isinstance(statuses,list) or len(statuses)>3 or any(type(v) is not int or str(v) not in stats['status_counts'] for v in statuses) or len(set(statuses))!=len(statuses):raise ValueError('Некорректные примеры документации Folio')
        observed=row.get('observed_status_counts',{})
        if not isinstance(observed,dict) or any(k not in stats['status_counts'] or type(v) is not int or not 0<v<=stats['status_counts'][k] for k,v in observed.items()):raise ValueError('Некорректные наблюдения документации Folio')
        result_row={'method':route[0],'path':route[1],'historical':clean_stats,'observed_status_counts':observed,'example_statuses':statuses}
        result_row['observations']=observed_facts({'responses':ep['responses'],'observed_status_counts':observed})
        if 'description' in row:
            text=clean_text(row['description'],900)
            if not text:raise ValueError('Недопустимое описание Folio')
            result_row['description']=text
        editorial=row.get('editorial',{})
        if not isinstance(editorial,dict) or set(editorial)-set(SECTIONS):raise ValueError('Некорректные пояснения Folio')
        targets=reference_targets(description_input(ep))
        clean={}
        for section,fields in SECTIONS.items():
            allowed={tuple(t.get(k) for k in fields):t for t in targets[section]}
            values=editorial.get(section,[])
            if not isinstance(values,list) or len(values)>40:raise ValueError('Слишком много пояснений Folio')
            used=set();clean[section]=[]
            for item in values:
                if not isinstance(item,dict) or any(not isinstance(item.get(k),str) for k in fields):raise ValueError('Некорректная ссылка в пояснении Folio')
                ident=tuple(item[k] for k in fields);target=allowed.get(ident)
                text=clean_text(item.get('description'))
                if target is None or ident in used or not text:raise ValueError('Пояснение Folio не соответствует контракту')
                used.add(ident);clean[section].append({**target,'description':text})
        if any(clean.values()):result_row['editorial']=clean
        result.append(result_row)
    if sum(r['historical']['count'] for r in result)>3000:raise ValueError('Историческая выборка Folio превышает 3000 записей')
    overview=layer.get('overview','')
    if overview and not clean_text(overview,1200):raise ValueError('Недопустимое общее описание Folio')
    return {'format':FORMAT,'format-version':VERSION,'generated-at':date(layer.get('generated-at')),
            'overview':clean_text(overview,1200),'methods':result}


def _nodes(root, layer):
    """Находим только локальные узлы описаний, не меняя общие схемы за $ref."""
    if layer.get('overview') and isinstance(root.get('info'),dict):yield ['info'],root['info'],layer['overview']
    def inline_field(node, path, pointer):
        for part in pointer.split('/')[1:]:
            if not isinstance(node,dict) or '$ref' in node:return None,None
            part=part.replace('~1','/').replace('~0','~')
            if part=='*':node=node.get('items');path=path+['items']
            else:node=(node.get('properties') or {}).get(part);path=path+['properties',part]
        if isinstance(node,dict) and '$ref' not in node:return path,node
        return None,None
    def fields(container, base, entries):
        if not isinstance(container,dict) or '$ref' in container:return
        content=container.get('content') or {}
        if not isinstance(content,dict) or not content:return
        media='application/json' if 'application/json' in content else next(iter(content))
        selected=content.get(media)
        if not isinstance(selected,dict) or '$ref' in selected:return
        for row in entries:
            path,node=inline_field(selected.get('schema'),base+['content',media,'schema'],row['path'])
            if node is not None:yield path,node,row['description']
    for row in layer['methods']:
        path=row['path'];method=row['method'].lower();group=root.get('paths',{}).get(path,{})
        if not isinstance(group,dict) or '$ref' in group:continue
        base=['paths',path,method];op=group.get(method)
        if not isinstance(op,dict) and isinstance(group.get('additionalOperations'),dict):
            actual=next((k for k in group['additionalOperations'] if k.lower()==method),None)
            if actual:base=['paths',path,'additionalOperations',actual];op=group['additionalOperations'][actual]
        if not isinstance(op,dict) or '$ref' in op:continue
        if row.get('description'):yield base,op,row['description']
        editorial=row.get('editorial',{})
        params={(p['name'],p['in']):p['description'] for p in editorial.get('parameters',[])}
        for i,p in enumerate(op.get('parameters',[])):
            if isinstance(p,dict) and '$ref' not in p and (p.get('name'),p.get('in')) in params:
                yield base+['parameters',i],p,params[(p['name'],p['in'])]
        responses=op.get('responses',{})
        for status,res in responses.items():
            if not isinstance(res,dict) or '$ref' in res:continue
            for entry in editorial.get('responses',[]):
                if entry['code']==str(status):yield base+['responses',status],res,entry['description']
            yield from fields(res,base+['responses',status],[e for e in editorial.get('response_fields',[]) if e['code']==str(status)])
        yield from fields(op.get('requestBody'),base+['requestBody'],editorial.get('request_fields',[]))


def apply_descriptions(root,layer):
    patches=[]
    for path,node,text in _nodes(root,layer):
        if node.get('description')==text:continue
        patches.append({'path':path,'present':'description' in node,'original':node.get('description'),'generated':text})
        node['description']=text
    return patches


def split_portable(raw,source=''):
    """Возвращаем исходный контракт и проверенный снимок, не доверяя его происхождению."""
    root=load_document(raw)
    if not isinstance(root,dict):return raw,None
    layer=root.get('x-folio')
    if not isinstance(layer,dict) or layer.get('format')!=FORMAT:return raw,None
    root=clone(root);layer=root.pop('x-folio')
    patches=layer.get('original-descriptions')
    if not isinstance(patches,list) or len(patches)>50000:raise ValueError('Некорректный список исходных описаний Folio')
    # Разрешаем менять только description в узлах, которые реально обогащает экспорт.
    original=clone(root);seen=set()
    for patch in patches:
        if not isinstance(patch,dict) or not isinstance(patch.get('path'),list) or not patch['path'] or len(patch['path'])>32 or any(type(k) not in (str,int) for k in patch['path']) or type(patch.get('present')) is not bool:raise ValueError('Некорректный путь описания Folio')
        path=tuple(patch['path'])
        if path in seen:raise ValueError('Повторяющийся путь описания Folio')
        seen.add(path);node=original
        try:
            for k in path:
                if isinstance(node,list) and type(k) is int and k>=0:node=node[k]
                elif isinstance(node,dict) and isinstance(k,str):node=node[k]
                else:raise KeyError(k)
        except (KeyError,IndexError,TypeError):raise ValueError('Описание Folio не найдено в контракте') from None
        if not isinstance(node,dict) or not isinstance(patch.get('generated'),str) or node.get('description')!=patch['generated'] or (patch['present'] and not isinstance(patch.get('original'),str)):raise ValueError('Описание Folio изменено или повреждено')
        if patch['present']:node['description']=patch['original']
        else:node.pop('description',None)
    if fingerprint(original)!=layer.get('contract-sha256'):raise ValueError('Контракт дополненного OpenAPI изменён. Удалите блок x-folio для обычного импорта.')
    # Сохраняем исходный URL для относительных серверов; он не является адресом для загрузки.
    original_source=layer.get('source-url','')
    if not isinstance(original_source,str) or len(original_source)>2048:raise ValueError('Некорректный исходный URL Folio')
    base_raw=encoded(original)
    spec=parse_spec(base_raw,original_source or source)
    doc=calculate(spec,[]);clean=_rows(doc,layer)
    check=clone(original)
    if apply_descriptions(check,clean)!=patches or check!=root:raise ValueError('Дополнения Folio не соответствуют исходному контракту')
    clean['source-url']=original_source
    return base_raw,clean


def restore_document(spec,layer,*,public=False, raw_spec=None, cfg=None):
    doc=calculate(spec,[])
    doc['generated_at']=layer['generated-at'];doc['imported_documentation']=True
    def safe(value,limit=650):
        text=clean_text(value,limit)
        if not public:return text
        if not text or contains(text,credentials(cfg)) or any(literal in text.casefold() for literal in private_literals):return ''
        return text
    if public:
        from .publication_safety import _contract_samples
        private_literals=set(_contract_samples(raw_spec or {}))
    doc['ai_overview_text']=safe(layer.get('overview',''),1200)
    rows={(r['method'],r['path']):r for r in layer['methods']}
    for ep in doc['endpoints']:
        row=rows.get((ep['method'],ep['path']),{})
        description=safe(row.get('description'),900)
        if description:ep.update(description=description,description_source='imported')
        if row.get('editorial'):
            clean={}
            targets=reference_targets(description_input(ep))
            for section,fields in SECTIONS.items():
                allowed={tuple(t.get(k) for k in fields):t for t in targets[section]}
                clean[section]=[]
                for item in row['editorial'].get(section,[]):
                    target=allowed.get(tuple(item.get(k) for k in fields));text=safe(item.get('description'))
                    if target and text:clean[section].append({**target,'description':text})
            ep['ai_enrichment']=clean
        if not public:
            ep['historical_statistics']=row.get('historical',{})
            ep['historical_example_statuses']=row.get('example_statuses',[])
            ep['historical_observations']=row.get('observations',[])
    if not public:doc['historical_requests']=sum(e.get('historical_statistics',{}).get('count',0) for e in doc['endpoints'])
    return doc


def prepare_import(cfg,files,project,metadata,spec,layer,keys):
    from .generator import render_html,render_markdown
    ident=uuid.uuid4().hex;prefix=f'apis/{project["api_id"]}/runs/{ident}/imported/'
    reject(layer,credentials(cfg));doc=restore_document(spec,layer)
    doc['base_url']=project.get('base_url','')
    objects={prefix+'portable.json':(encoded(layer),'application/json'),
             prefix+'documentation.html':(render_html(doc,'Импорт Folio'),'text/html; charset=utf-8'),
             prefix+'documentation.md':(render_markdown(doc),'text/markdown; charset=utf-8')}
    for key,(content,typ) in objects.items():
        reject(content,credentials(cfg));keys.append(key);files.put(key,content,typ)
    now=utcnow()
    return {'kind':'imported_documentation','run_id':ident,'api_id':project['api_id'],'spec_id':metadata['spec_id'],
            'version':metadata['version'],'spec_sha256':metadata['sha256'],'status':'done','stage':'done','created_at':now,'finished_at':now,
            'html_key':prefix+'documentation.html','markdown_key':prefix+'documentation.md','_portable_key':prefix+'portable.json',
            'ai_mode':'imported','total':len(doc['endpoints']),'endpoints':len(doc['endpoints']),'requests':0,'sample_log_count':0,
            'settings_fingerprint':settings_fingerprint(project),'message':'Документация восстановлена из OpenAPI'}


def export_document(deps,project,metadata,run):
    cfg,store,files,ai=deps
    raw=files.get(metadata['object_key']);source=metadata.get('source_url','')
    spec=parse_spec(raw,source,include_contract=True);root=clone(spec['_contract_root'])
    if 'x-folio' in root:raise APIError(409,'Исходный контракт уже содержит зарезервированный блок x-folio')
    if run.get('_portable_key'):
        layer=json.loads(files.get(run['_portable_key']))
    else:
        from .publication_safety import _restore_editorial
        doc=calculate(spec,[]);_restore_editorial(cfg,files,doc,spec['_contract_root'],run)
        snapshot={}
        if run.get('_snapshot_key'):
            snapshot=json.loads(files.get(run['_snapshot_key'])).get('doc',{})
        layer={'format':FORMAT,'format-version':VERSION,'generated-at':run.get('finished_at') or run['created_at'],
               'overview':doc.get('ai_overview_text',''),'methods':portable_rows(doc,snapshot)}
    layer=_rows(calculate(spec,[]),layer)
    layer['source-url']=source;layer['contract-sha256']=fingerprint(root)
    layer['original-descriptions']=apply_descriptions(root,layer)
    root['x-folio']=layer
    output=yaml.safe_dump(root,allow_unicode=True,sort_keys=False).encode('utf8')
    if len(output)>MAX_SIZE:raise APIError(413,'Дополненный OpenAPI превышает 2 МБ. Скачайте HTML или исходную спецификацию.')
    reject(output,credentials(cfg))
    try:
        validate_tree(root)
        check=parse_spec(output,source)
        # При недоступном формальном валидаторе допустима только уже ограниченная
        # проверка исходного контракта; ошибки и ухудшение статуса запрещены.
        status=check['compatibility']['validation']['status']
        before=spec['compatibility']['validation']['status']
        if status=='invalid' or before=='invalid' or (before=='valid' and status!='valid'):
            raise ValueError('Проверка валидности спецификации не пройдена')
        split_portable(output,source)
    except ValueError as exc:raise APIError(409,'Не удалось проверить дополненный OpenAPI: '+str(exc)) from None
    return output

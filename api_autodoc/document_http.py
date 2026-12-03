# Обрабатывает маршруты просмотра, экспорта и публичного доступа к документации.
"""HTTP-маршруты для авторизованных загрузок и публичных документов с отзывом доступа по токену."""
import re
import hmac
from urllib.parse import parse_qs
from .project_access import APIError, repo, get_project, require_owner
from .project_specs import load_spec
from .session import admin
from .document_delivery import export_headers, artifact_response


def handle_documents(method,path,headers,deps,query=""):
    download_html = parse_qs(query).get("download") == ["1"]
    cfg,store,files,ai=deps
    repository=repo(store)
    share=re.fullmatch(r'/share/([a-z0-9-]{1,64})/([A-Za-z0-9_-]{43})',path)
    if share and method=='GET':
        api_id,token=share.groups();project=get_project(repository,api_id)
        if not project.get('share_token') or not hmac.compare_digest(token,project['share_token']):
            raise APIError(404,'Ссылка недоступна')
        from .accounts import check_active
        check_active(store,project.get('owner_id','legacy'))
        run=repository.get('runs',api_id,project.get('latest_run_id')) if project.get('latest_run_id') else None
        if not run or run.get('status')!='done':raise APIError(404,'Документация недоступна')
        metadata=repository.get('specs',api_id,run['spec_id'])
        if not metadata:raise APIError(404,'Документация недоступна')
        from .publication import render_public
        html=render_public(cfg,files,metadata,run)
        return {'statusCode':200,'headers':{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','X-Robots-Tag':'noindex, nofollow','Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"},'body':html,'isBase64Encoded':False}
    archived_spec=re.fullmatch(r'/projects/([^/]+)/specs/([a-zA-Z0-9-]{1,128})/openapi',path)
    if archived_spec and method=='GET':
        owner=admin(headers,cfg,store=store)
        api_id,spec_id=archived_spec.groups();project=require_owner(get_project(repository,api_id),owner)
        metadata=repository.get('specs',api_id,spec_id)
        if not metadata:raise APIError(404,'Версия спецификации не найдена')
        return artifact_response(deps,metadata['object_key'],'application/yaml; charset=utf-8',export_headers(project,metadata.get('version'),'yaml'))
    historical=re.fullmatch(r'/projects/([^/]+)/runs/([^/]+)/(docs|docs.md)',path)
    if historical and method=='GET':
        owner=admin(headers,cfg,store=store)
        api_id,run_id,kind=historical.groups(); project=require_owner(get_project(repository,api_id),owner)
        if not re.fullmatch('[a-zA-Z0-9-]{1,128}',run_id): raise APIError(400,'Некорректный run_id')
        run=repository.get('runs',api_id,run_id)
        if not run or run.get('status')!='done': raise APIError(404,'Успешная генерация не найдена')
        key=run.get('markdown_key' if kind=='docs.md' else 'html_key')
        if not key: raise APIError(404,'Этот исторический формат не сохранён')
        return artifact_response(deps,key,('text/markdown' if kind=='docs.md' else 'text/html')+'; charset=utf-8',export_headers(project,run.get('version'),'md') if kind=='docs.md' else export_headers(project,run.get('version'),'html') if download_html else None)
    published=re.fullmatch(r'/projects/([^/]+)/(docs|docs.md|openapi)',path)
    if published and method=='GET':
        owner=admin(headers,cfg,store=store)
        api_id,kind=published.groups(); project=require_owner(get_project(repository,api_id),owner)
        if kind=='openapi' and parse_qs(query).get('enriched') == ['1']:
            run=repository.get('runs',api_id,project.get('latest_run_id')) if project.get('latest_run_id') else None
            if not run or run.get('status')!='done':raise APIError(404,'Документация ещё не создана')
            metadata=repository.get('specs',api_id,run['spec_id'])
            if not metadata:raise APIError(404,'Версия спецификации не найдена')
            from .portable_openapi import export_document
            from .project_deletion import put_object
            import hashlib
            content=export_document(deps,project,metadata,run)
            key=f'apis/{api_id}/runs/{run["run_id"]}/exports/openapi-{hashlib.sha256(content).hexdigest()}.yaml'
            put_object(deps,api_id,key,content,'application/yaml; charset=utf-8')
            return artifact_response(deps,key,'application/yaml; charset=utf-8',export_headers(project,str(run.get('version',''))+'-folio','yaml'))
        if kind=='openapi':
            metadata,_=load_spec(deps,project); key=metadata['object_key']; typ='application/yaml'
        else:
            if not project.get('latest_run_id'): raise APIError(404,'Документация ещё не создана')
            run=repository.get('runs',api_id,project['latest_run_id'])
            key=run['markdown_key' if kind=='docs.md' else 'html_key']; typ='text/markdown' if kind=='docs.md' else 'text/html'
        extra=export_headers(project,run.get('version'),'md') if kind=='docs.md' else export_headers(project,metadata.get('version'),'yaml') if kind=='openapi' else export_headers(project,run.get('version'),'html') if download_html else {}
        return artifact_response(deps,key,typ+'; charset=utf-8',extra)
    return None

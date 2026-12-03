# Обрабатывает HTTP-операции платформы и сессий.
"""HTTP-адаптер операций проектов и сессий. Старые импорты остаются доступными."""
import hmac
import re
import secrets
import time
from .project_access import DEMO, ID
from .project_access import APIError, repo, digest, public, settings_fingerprint, project_view, require_id, get_project, all_projects, owns, require_owner
from .project_specs import spec_input, text_field, validate_settings, create_project, update_spec, load_spec
from .project_logs import ingest, sanitize_rows, analyze
from .session import profile_label, display_profile, session_details, session_value, session_response, admin
from .document_delivery import export_headers, artifact_response

def generate_project(deps,api_id,options=None):
    from .generation_jobs import synchronous
    return synchronous(deps,api_id,options)


def handle(method,path,body,headers,deps,query=""):
    from .http_response import respond
    from .platform_ui import render_platform
    cfg,store,files,ai=deps
    if path in ('/','/connect','/login','/help','/help/integration','/help/import','/help/openapi','/help/start','/help/privacy','/help/generation','/help/activity','/help/troubleshooting') or re.fullmatch(r'/projects/[a-z0-9-]+(?:/(?:overview|logs|import|runs|integration|settings|spec))?',path):
        if method!='GET': return respond(405,{'error':'Метод не поддерживается'})
        if path=='/help':path='/help/start'
        from .resilience import DatabaseUnavailable
        degraded=False
        try:claim=session_details(headers,cfg,store) if path!='/login' else None
        except Exception as exc:
            if not isinstance(exc,DatabaseUnavailable):raise
            claim=None;degraded=True
        profile=({'owner_id':claim[1],'profile':claim[2]} if claim else None)
        return {'statusCode':200,'headers':{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
                'Content-Security-Policy':"default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self' https://storage.yandexcloud.net; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'",
                'X-Frame-Options':'DENY','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'},
                'isBase64Encoded':False,'body':render_platform(path, session_verified=bool(claim), initial_profile=profile, degraded=degraded, yandex_id_enabled=cfg.yandex_id_enabled, access_code_enabled=cfg.access_code_enabled)}
    if path=='/api/session':
        return handle_session(method,body,headers,cfg,store)
    from .document_http import handle_documents
    result=handle_documents(method,path,headers,deps,query=query)
    if result is not None:return result
    from .project_http import handle_projects
    return handle_projects(method,path,body,headers,deps,query)


def handle_session(method,body,headers,cfg,store):
    from .http_response import respond
    from .accounts import verify_code, read_session, response, revoke
    secure='; Secure' if cfg.db_backend=='ydb' or cfg.storage_backend=='s3' or headers.get('x-forwarded-proto')=='https' else ''
    if cfg.yandex_id_enabled and cfg.yandex_id_redirect_uri.startswith('https://'):secure='; Secure'
    if method=='POST':
        if not cfg.access_code_enabled:raise APIError(403,'Вход по коду отключён')
        verify_code(store,cfg,body)
        revoke(store,cfg,headers)
        return session_response(cfg,secrets.token_hex(24),secure,store=store)
    if method=='GET':
        found=read_session(store,cfg,headers,renew=True)
        if found:return response(cfg,*found,secure)
        if hmac.compare_digest(str(headers.get('x-admin-token','')).encode(),cfg.admin_token.encode()):return respond(200,{'csrf':None})
        raise APIError(401,'Войдите в Folio')
    if method!='DELETE':raise APIError(405,'Метод не поддерживается')
    # Изменение данных из браузера всегда требует собственного CSRF-токена, а не служебного заголовка.
    claim=session_details(headers,cfg,store)
    if not claim:raise APIError(401,'Войдите в Folio')
    if not hmac.compare_digest(str(headers.get('x-csrf-token','')).encode(),claim[0].encode()):raise APIError(403,'Обновите страницу: проверка CSRF не пройдена')
    revoke(store,cfg,headers,all_sessions=isinstance(body,dict) and body.get('all_sessions') is True)
    return respond(200,{'ok':True},{'Set-Cookie':'autodoc_session=; HttpOnly; SameSite='+('Lax' if cfg.yandex_id_enabled else 'Strict')+'; Path=/; Max-Age=0'+secure})

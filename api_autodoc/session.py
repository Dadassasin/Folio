# Проверяет авторизацию и права текущей сессии.
"""Отображение сессии и правила HTTP-доступа."""
import hmac
from .project_access import APIError
from .account_identity import profile_label, display_profile





def session_details(headers,cfg,store):
    from .accounts import read_session
    found=read_session(store,cfg,headers)
    if not found:return None
    _,row=found
    return row['csrf'],row['owner_id'],row['profile']


def session_value(headers,cfg,store):
    details=session_details(headers,cfg,store)
    return details[0] if details else None


def session_response(cfg,nonce,secure,owner='legacy',profile=None,*,store):
    from .accounts import create_session,response
    token,row=create_session(store,cfg,nonce,owner,profile)
    return response(cfg,token,row,secure)


def admin(headers,cfg,method='GET',*,store):
    token=str(headers.get('x-admin-token',''))
    if token and hmac.compare_digest(token.encode(),cfg.admin_token.encode()):return 'legacy'
    claim=session_details(headers,cfg,store)
    if not claim:raise APIError(401,'Войдите в Folio')
    csrf,owner,_=claim
    if method not in ('GET','HEAD') and not hmac.compare_digest(str(headers.get('x-csrf-token','')).encode(),csrf.encode()):
        raise APIError(403,'Обновите страницу: проверка CSRF не пройдена')
    return owner

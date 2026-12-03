# Хранит состояние аккаунтов, сессий и событий авторизации.
"""Постоянное состояние аутентификации. В БД нет учётных данных OAuth и токенов Bearer."""
import hashlib
import hmac
import re
import secrets
import time
from http.cookies import SimpleCookie, CookieError

IDLE_TTL = 86400
ABSOLUTE_TTL = 7 * IDLE_TTL
CODE_LIMIT = 10
CODE_WINDOW = 300
from .account_identity import OWNER


def repository(store):
    from .project_access import repo
    return repo(store)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def account(tx, owner):
    return tx.get('auth', 'accounts', owner)


def allowed(tx, owner):
    row = account(tx, owner)
    return not row or row.get('status') == 'active'


def require_active(tx, owner):
    from .project_access import APIError
    if not allowed(tx, owner):
        raise APIError(403, 'Доступ к аккаунту ограничен')


def check_active(store, owner):
    repository(store).transaction(lambda tx: require_active(tx, owner))


def signature(cfg, value):
    key = cfg.session_secret if cfg.yandex_id_enabled else cfg.admin_token
    return hmac.new(key.encode(), ('folio-session-v2:'+cfg.yandex_id_client_id+':'+hash_token(cfg.admin_token)+':'+value).encode(), hashlib.sha256).hexdigest()


def parse_cookie(cfg, headers):
    try:
        jar = SimpleCookie(); jar.load(headers.get('cookie', ''))
        version, token, expires, mac = jar['autodoc_session'].value.split('.')
        if version != 'v2' or not re.fullmatch('[a-f0-9]{64}', token): return None
        payload = f'v2.{token}.{expires}'
        if not hmac.compare_digest(signature(cfg,payload),mac): return None
        if int(expires) <= time.time(): return None
        return token
    except (KeyError, ValueError, TypeError, CookieError): return None


def create_session(store, cfg, nonce, owner, profile):
    from .account_identity import display_profile
    now = int(time.time()); token = secrets.token_hex(32); ident = hash_token(token)
    def write(tx):
        row = account(tx,owner) or {'owner_id':owner,'status':'active','epoch':0,'created_at':now}
        require_active(tx,owner)
        row['last_login_at']=now
        row['profile']=display_profile(profile) if owner!='legacy' else {}
        tx.put('auth','accounts',row,owner)
        session={'id':ident,'owner_id':owner,'csrf':nonce,'epoch':row['epoch'],'expires_at':now+IDLE_TTL,'absolute_at':now+ABSOLUTE_TTL}
        tx.put('auth','sessions',session,ident)
        return {**session,'profile':row['profile']}
    return token,repository(store).transaction(write)


def read_session(store,cfg,headers,renew=False):
    token=parse_cookie(cfg,headers)
    if not token:return None
    ident=hash_token(token);now=int(time.time())
    def read(tx):
        row=tx.get('auth','sessions',ident)
        if not row or min(row['expires_at'],row['absolute_at'])<=now:return None
        owner=row['owner_id'];user=account(tx,owner)
        if not user or user['status']!='active' or user['epoch']!=row['epoch']:return None
        if owner=='legacy' and not cfg.access_code_enabled:return None
        if owner!='legacy' and (not cfg.yandex_id_enabled or not OWNER.fullmatch(owner)):return None
        if renew:
            row['expires_at']=min(now+IDLE_TTL,row['absolute_at'])
            tx.put('auth','sessions',row,ident)
        return {**row,'profile':user.get('profile',{})}
    row=repository(store).transaction(read)
    return (token,row) if row else None


def response(cfg,token,row,secure):
    from .http_response import respond
    expires=row['expires_at'];payload=f'v2.{token}.{expires}'
    value=payload+'.'+signature(cfg,payload)
    result={'csrf':row['csrf'],'expires_at':expires}
    if cfg.yandex_id_enabled:
        result['owner_id']=row['owner_id']
        if row['owner_id']!='legacy':result['profile']=row['profile']
    same_site='Lax' if cfg.yandex_id_enabled else 'Strict'
    return respond(200,result,{'Set-Cookie':f'autodoc_session={value}; HttpOnly; SameSite={same_site}; Path=/; Max-Age={max(0,expires-int(time.time()))}'+secure})


def revoke(store,cfg,headers,all_sessions=False):
    token=parse_cookie(cfg,headers)
    if not token:return
    ident=hash_token(token)
    def write(tx):
        row=tx.get('auth','sessions',ident)
        if not row:return
        if all_sessions:
            user=account(tx,row['owner_id'])
            if user and user['epoch']==row['epoch']:
                user['epoch']+=1;tx.put('auth','accounts',user,row['owner_id'])
        tx.remove('auth','sessions',ident)
    repository(store).transaction(write)


def verify_code(store,cfg,body):
    """Общий лимит отказов в БД; не используем недоверенные перенаправленные IP как ключи."""
    from .project_access import APIError
    now=int(time.time())
    valid=isinstance(body,dict) and hmac.compare_digest(str(body.get('token','')).encode(),cfg.admin_token.encode())
    def attempt(tx):
        row=tx.get('auth','limits','access-code') or {}
        if row.get('until',0)<=now:row={'until':now+CODE_WINDOW,'failures':0}
        if row['failures']>=CODE_LIMIT:return 429
        if valid:
            tx.remove('auth','limits','access-code');return 200
        row['failures']+=1;tx.put('auth','limits',row,'access-code');return 403
    status=repository(store).transaction(attempt)
    if status==429:raise APIError(429,'Слишком много попыток входа. Повторите через несколько минут.')
    if status!=200:raise APIError(403,'Неверный токен')


def register_oauth(store,state,expires):
    ident=hash_token(state)
    repository(store).transaction(lambda tx:tx.put('auth','oauth',{'id':ident,'expires_at':expires},ident))


def consume_oauth(store,state):
    ident=hash_token(state)
    def consume(tx):
        row=tx.get('auth','oauth',ident)
        if not row:return False
        tx.remove('auth','oauth',ident)
        return row['expires_at']>time.time()
    return repository(store).transaction(consume)


def audit(tx, action, owner):
    ident=f'{int(time.time()):012d}-{secrets.token_hex(12)}'
    tx.put('auth','audit',{'id':ident,'action':action,'owner_id':owner,'at':int(time.time())},ident)

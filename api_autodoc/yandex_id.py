# Реализует OAuth-вход через Яндекс ID.
"""Авторизация Яндекс ID через код OAuth. Токены провайдера не сохраняются; минимальные данные отображения хранятся в записи аккаунта."""
import base64
import hashlib
import hmac
import json
import secrets
import re
import time
from http.cookies import SimpleCookie, CookieError
from urllib.parse import urlencode, parse_qs, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

OAUTH_COOKIE='folio_oauth'
OAUTH_PATH='/auth/yandex/callback'
TTL=600


def _b64(value):
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def _signature(cfg, payload):
    return hmac.new(cfg.session_secret.encode(), ('folio-oauth-v1:'+payload).encode(), hashlib.sha256).hexdigest()


def _pack(cfg, state, verifier):
    payload=_b64(json.dumps([int(time.time())+TTL,state,verifier,cfg.yandex_id_client_id,cfg.yandex_id_redirect_uri],separators=(',',':')).encode())
    return payload+'.'+_signature(cfg,payload)


def _unpack(cfg, headers):
    try:
        jar=SimpleCookie();jar.load(headers.get('cookie',''))
        payload,signature=jar[OAUTH_COOKIE].value.rsplit('.',1)
        if not hmac.compare_digest(signature,_signature(cfg,payload)):return None
        expires,state,verifier,client,callback=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
        if int(expires)<=time.time() or client!=cfg.yandex_id_client_id or callback!=cfg.yandex_id_redirect_uri:return None
        return state,verifier
    except (ValueError,KeyError,TypeError,UnicodeError,CookieError):return None


def secure_flag(cfg):
    return '; Secure' if urlsplit(cfg.yandex_id_redirect_uri).scheme=='https' else ''


def _cookie(cfg, value='', ttl=0):
    return f'{OAUTH_COOKIE}={value}; HttpOnly; SameSite=Lax; Path={OAUTH_PATH}; Max-Age={ttl}'+secure_flag(cfg)


def redirect(location, cookie=None):
    headers={'Location':location,'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'}
    if cookie:headers['Set-Cookie']=cookie
    return {'statusCode':303,'headers':headers,'body':'','isBase64Encoded':False}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def request_json(url, data=None, headers=None):
    req=Request(url,data=urlencode(data).encode() if data is not None else None,
                headers={'Accept':'application/json',**(headers or {})})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=20) as response:
        raw=response.read(65537)
        if len(raw)>65536:raise ValueError('Oversized OAuth response')
        result=json.loads(raw)
        if not isinstance(result,dict):raise ValueError('Invalid OAuth response')
        return result


def identity(cfg, code, verifier):
    token=request_json('https://oauth.yandex.ru/token',{
        'grant_type':'authorization_code','code':code,'client_id':cfg.yandex_id_client_id,
        'client_secret':cfg.yandex_id_client_secret,'code_verifier':verifier},
        {'Content-Type':'application/x-www-form-urlencoded'}).get('access_token')
    if not isinstance(token,str) or not token or len(token)>4096 or any(c.isspace() for c in token):raise ValueError('Invalid OAuth token')
    profile=request_json('https://login.yandex.ru/info?format=json',headers={'Authorization':'OAuth '+token})
    uid=profile.get('id')
    if profile.get('client_id')!=cfg.yandex_id_client_id or not isinstance(uid,str) or not uid or len(uid)>256:
        raise ValueError('Invalid Yandex identity')
    # Стабильно для каждого OAuth-приложения, независимо от изменяемого имени или почты.
    from .account_identity import profile_label, display_profile
    owner='yandex-'+hashlib.sha256((cfg.yandex_id_client_id+'\0'+uid).encode()).hexdigest()
    name=' '.join(filter(None,(profile_label(profile.get('first_name')),profile_label(profile.get('last_name')))))
    return owner,display_profile({'name':name or profile_label(profile.get('real_name')) or profile_label(profile.get('display_name')), 'login':profile.get('login')})


def handle(method,path,query,headers,cfg,store):
    from .http_response import respond
    from .session import session_response
    from .project_access import APIError
    from .accounts import register_oauth, consume_oauth, revoke
    if not cfg.yandex_id_enabled:return respond(404,{'error':'Вход через Яндекс ID отключён'})
    if method!='GET':return respond(405,{'error':'Метод не поддерживается'})
    if path=='/auth/yandex/start':
        state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
        challenge=_b64(hashlib.sha256(verifier.encode()).digest())
        url='https://oauth.yandex.ru/authorize?'+urlencode({'response_type':'code','client_id':cfg.yandex_id_client_id,
            'redirect_uri':cfg.yandex_id_redirect_uri,'scope':'login:info','state':state,
            'code_challenge':challenge,'code_challenge_method':'S256','force_confirm':'yes'})
        register_oauth(store,state,int(time.time())+TTL)
        return redirect(url,_cookie(cfg,_pack(cfg,state,verifier),TTL))
    if path!=OAUTH_PATH:return respond(404,{'error':'Маршрут не найден'})
    def failure(reason):return redirect('/login?oauth='+reason,_cookie(cfg))
    pending=_unpack(cfg,headers)
    try:params=parse_qs(query,max_num_fields=20,keep_blank_values=True)
    except ValueError:return failure('state')
    states=params.get('state',[]);codes=params.get('code',[])
    if not pending or len(states)!=1 or not re.fullmatch(r'[A-Za-z0-9_-]{43}',states[0]) or not hmac.compare_digest(states[0],pending[0]):return failure('state')
    if not consume_oauth(store,states[0]):return failure('state')
    if 'error' in params:return failure('denied')
    if len(codes)!=1 or not codes[0] or len(codes[0])>2048:return failure('state')
    try:owner,profile=identity(cfg,codes[0],pending[1])
    except Exception:
        # Не записываем коды, ответы с токенами, данные профиля и секреты клиента.
        return failure('provider')
    try:session=session_response(cfg,secrets.token_hex(24),secure_flag(cfg),owner,profile,store=store)
    except APIError:return failure('blocked')
    revoke(store,cfg,headers)
    result=redirect('/')
    result['multiValueHeaders']={'Set-Cookie':[session['headers']['Set-Cookie'],_cookie(cfg)]}
    return result

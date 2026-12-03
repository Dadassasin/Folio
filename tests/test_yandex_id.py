# Автоматизированные проверки OAuth-авторизации через Яндекс ID.
import hashlib
import base64
import json
from dataclasses import replace
from urllib.parse import parse_qs,urlsplit,urlencode
import pytest
from api_autodoc import yandex_id
from api_autodoc.platform import repo, generate_project, session_response
from api_autodoc.service import dispatch,cloud_handler
from api_autodoc.transfer_projects import transfer
from test_platform import system, spec, data, log, create


@pytest.fixture
def oauth_system(system):
    cfg,*rest=system
    cfg=replace(cfg,yandex_id_enabled=True,yandex_id_client_id='folio-client',yandex_id_client_secret='folio-oauth-secret',
                session_secret='s'*48,admin_token='strong-legacy-token-1234567890',access_code_enabled=True,
                yandex_id_redirect_uri='http://127.0.0.1:8000/auth/yandex/callback')
    cfg.validate()
    return (cfg,*rest)


def call(deps,method,path,body=None,headers=None,query=''):
    return dispatch(method,path,body,headers or {},deps=deps,query=query)


def start(deps):
    r=call(deps,'GET','/auth/yandex/start')
    assert r['statusCode']==303
    q=parse_qs(urlsplit(r['headers']['Location']).query)
    assert q['redirect_uri']==[deps[0].yandex_id_redirect_uri]
    assert q['scope']==['login:info'] and q['code_challenge_method']==['S256']
    assert q['force_confirm']==['yes']
    cookie=r['headers']['Set-Cookie']
    assert 'HttpOnly' in cookie and 'SameSite=Lax' in cookie and 'Max-Age=600' in cookie
    assert deps[0].yandex_id_client_secret not in r['headers']['Location']
    return q,{'Cookie':cookie.split(';')[0]}


def login(deps,monkeypatch,uid):
    q,h=start(deps); calls=[]
    def mock(url,data=None,headers=None):
        calls.append(url)
        if url.endswith('/token'):
            assert data['code']=='one-time-code' and data['client_id']==deps[0].yandex_id_client_id
            assert data['client_secret']==deps[0].yandex_id_client_secret
            challenge=base64.urlsafe_b64encode(hashlib.sha256(data['code_verifier'].encode()).digest()).decode().rstrip('=')
            assert challenge==q['code_challenge'][0]
            return {'access_token':'provider-token','refresh_token':'never-store-this'}
        assert headers['Authorization']=='OAuth provider-token'
        return {'client_id':deps[0].yandex_id_client_id,'id':uid,'login':'private-login','first_name':'Private','sex':'male'}
    monkeypatch.setattr(yandex_id,'request_json',mock)
    r=call(deps,'GET','/auth/yandex/callback',headers=h,query=urlencode({'state':q['state'][0],'code':'one-time-code'}))
    assert r['statusCode']==303 and r['headers']['Location']=='/' and len(calls)==2
    session,clear=r['multiValueHeaders']['Set-Cookie']
    assert 'HttpOnly' in session and 'Max-Age=0' in clear
    assert all(x not in str(r) for x in ('provider-token','never-store-this','private-login','one-time-code'))
    h={'Cookie':session.split(';')[0]}
    session=data(call(deps,'GET','/api/session',headers=h))
    h['X-CSRF-Token']=session['csrf']
    return h,session['owner_id']


def test_oauth_flow_and_privacy(oauth_system,monkeypatch):
    h,owner=login(oauth_system,monkeypatch,'111')
    assert owner.startswith('yandex-') and len(owner)==71
    assert login(oauth_system,monkeypatch,'111')[1]==owner
    assert login(oauth_system,monkeypatch,'222')[1]!=owner
    assert data(call(oauth_system,'GET','/api/projects',headers=h))=={'projects':[]}
    assert call(oauth_system,'DELETE','/api/session',headers={'Cookie':h['Cookie']})['statusCode']==403
    assert 'Max-Age=0' in call(oauth_system,'DELETE','/api/session',headers=h)['headers']['Set-Cookie']


def test_oauth_rejects_bad_state_and_provider(oauth_system,monkeypatch):
    q,h=start(oauth_system)
    def fail(*a,**kw):raise AssertionError('provider must not be called')
    monkeypatch.setattr(yandex_id,'request_json',fail)
    for query,headers in [('state=wrong&code=one',h),('state=é&code=one',h),(urlencode({'state':q['state'][0],'code':'one'}),{}),(urlencode({'state':q['state'][0],'code':'one'}),{'Cookie':h['Cookie']+'tampered'}),('state='+q['state'][0]+'&state='+q['state'][0]+'&code=one',h)]:
        r=call(oauth_system,'GET','/auth/yandex/callback',headers=headers,query=query)
        assert r['headers']['Location']=='/login?oauth=state'
    r=call(oauth_system,'GET','/auth/yandex/callback',headers=h,query=urlencode({'state':q['state'][0],'error':'access_denied'}))
    assert r['headers']['Location']=='/login?oauth=denied'
    q,h=start(oauth_system)
    monkeypatch.setattr(yandex_id,'request_json',lambda *a,**kw:{'access_token':'token','id':'123','client_id':'wrong'})
    r=call(oauth_system,'GET','/auth/yandex/callback',headers=h,query=urlencode({'state':q['state'][0],'code':'one'}))
    assert r['headers']['Location']=='/login?oauth=provider'


def test_project_isolation_all_routes(oauth_system,monkeypatch):
    a,owner=login(oauth_system,monkeypatch,'111');b,_=login(oauth_system,monkeypatch,'222')
    legacy={'X-Admin-Token':oauth_system[0].admin_token}
    pa=data(call(oauth_system,'POST','/api/projects',{'spec':spec(),'owner_id':'legacy'},a),201)
    pb=data(call(oauth_system,'POST','/api/projects',{'spec':spec('Other')},b),201)
    old=data(call(oauth_system,'POST','/api/projects',{'spec':spec('Legacy')},legacy),201)
    ident=pa['api_id'];base='/api/projects/'+ident;docs='/projects/'+ident
    assert repo(oauth_system[1]).get('apis',ident)['owner_id']==owner and 'owner_id' not in pa
    assert [p['api_id'] for p in data(call(oauth_system,'GET','/api/projects',headers=a))['projects']]==[ident]
    assert [p['api_id'] for p in data(call(oauth_system,'GET','/api/projects',headers=b))['projects']]==[pb['api_id']]
    assert [p['api_id'] for p in data(call(oauth_system,'GET','/api/projects',headers=legacy))['projects']]==[old['api_id']]
    assert call(oauth_system,'POST',base+'/logs',log(),{'X-Ingest-Key':pa['ingest_key']})['statusCode']==200
    result=generate_project(oauth_system,ident);run=result['run_id']
    paths=[base,base+'/share',base+'/logs',base+'/spec',base+'/spec/versions',base+'/stats',base+'/runs',base+'/runs/'+run,base+'/document-preview',docs+'/docs',docs+'/docs.md',docs+'/openapi',docs+'/runs/'+run+'/docs',docs+'/runs/'+run+'/docs.md',docs+'/specs/'+pa['active_spec_id']+'/openapi']
    for path in paths:
        assert call(oauth_system,'GET',path,headers=a)['statusCode']==200,path
        assert call(oauth_system,'GET',path,headers=b)['statusCode']==404,path
        assert call(oauth_system,'GET',path,headers=legacy)['statusCode']==404,path
    for method,path,body in [('POST',base+'/share',{'mode':'enable'}),('PATCH',base,{'name':'Stolen'}),('POST',base+'/token',{}),('POST',base+'/generate',{}),('POST',base+'/spec',{'spec':spec()}),('POST',base+'/logs',log()),('POST',base+'/logs/import',{}),('DELETE',base,{'confirm':pa['name']})]:
        assert call(oauth_system,method,path,body,b)['statusCode']==404,(method,path)
    assert call(oauth_system,'PATCH',base,{'name':'Renamed'}, {'Cookie':a['Cookie']})['statusCode']==403
    assert call(oauth_system,'GET','/stats',headers=b)['statusCode']==404
    assert call(oauth_system,'GET','/stats')['statusCode']==401
    assert call(oauth_system,'DELETE',base,{'confirm':pa['name']},a)['statusCode']==200
    assert call(oauth_system,'DELETE',base,{'confirm':pa['name']},b)['statusCode']==404
    assert call(oauth_system,'DELETE',base,{'confirm':pa['name']},a)['statusCode']==200


def test_code_disabled_and_secure_config(oauth_system,monkeypatch):
    cfg,*rest=oauth_system
    disabled=(replace(cfg,access_code_enabled=False),*rest)
    assert call(disabled,'POST','/api/session',{'token':cfg.admin_token})['statusCode']==403
    assert call(disabled,'GET','/login')['statusCode']==200
    assert 'accessCodeEnabled=false' in call(disabled,'GET','/login')['body']
    h,_=login(disabled,monkeypatch,'111')
    assert call(disabled,'GET','/api/projects',headers=h)['statusCode']==200
    secure=(replace(cfg,yandex_id_redirect_uri='https://folio.example/auth/yandex/callback'),*rest)
    assert 'Secure' in call(secure,'GET','/auth/yandex/start')['headers']['Set-Cookie']
    for config in (replace(cfg,session_secret='weak'),replace(cfg,admin_token='local-only-token'),replace(cfg,yandex_id_redirect_uri='http://example.com/auth/yandex/callback'),replace(cfg,yandex_id_client_secret='')):
        with pytest.raises(ValueError):config.validate()


def test_legacy_transfer_requires_explicit_apply(oauth_system,monkeypatch):
    cfg=oauth_system[0];legacy={'X-Admin-Token':cfg.admin_token}
    p=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},legacy),201)
    h,owner=login(oauth_system,monkeypatch,'111');ident=p['api_id'];path='/api/projects/'+ident
    assert call(oauth_system,'GET',path,headers=h)['statusCode']==404
    assert transfer(oauth_system,owner,[ident])['mode']=='dry-run'
    assert call(oauth_system,'GET',path,headers=h)['statusCode']==404
    assert transfer(oauth_system,owner,[ident],True)['mode']=='apply'
    assert call(oauth_system,'GET',path,headers=h)['statusCode']==200
    assert call(oauth_system,'GET',path,headers=legacy)['statusCode']==404
    with pytest.raises(ValueError):transfer(oauth_system,owner,[ident],True)


def test_cloud_callback_query_and_multiple_cookies(oauth_system,monkeypatch):
    from api_autodoc import service
    q,h=start(oauth_system)
    monkeypatch.setattr(service,'dependencies',lambda:oauth_system)
    monkeypatch.setattr(yandex_id,'request_json',lambda *a,**kw:{'access_token':'token','client_id':'folio-client','id':'111'})
    r=cloud_handler({'httpMethod':'GET','url':'/auth/yandex/callback','headers':h,'queryStringParameters':{'state':q['state'][0],'code':'one'}},None)
    assert r['statusCode']==303 and r['headers']['Location']=='/'
    assert len(r['multiValueHeaders']['Set-Cookie'])==2


def test_disabled_by_default_and_old_cookie_not_accepted(system,oauth_system):
    assert call(system,'GET','/auth/yandex/start')['statusCode']==404
    old=call(system,'POST','/api/session',{'token':system[0].admin_token})
    h={'Cookie':old['headers']['Set-Cookie'].split(';')[0]}
    assert call(oauth_system,'GET','/api/session',headers=h)['statusCode']==401


def test_loopback_http_oauth_cookie_roundtrip(oauth_system,monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from http.cookiejar import CookieJar
    from urllib.request import build_opener,HTTPCookieProcessor,ProxyHandler,Request
    from urllib.error import HTTPError
    from api_autodoc import local_server
    cfg,*rest=oauth_system
    server=ThreadingHTTPServer(('127.0.0.1',0),local_server.Handler)
    base=f'http://127.0.0.1:{server.server_port}'
    deps=(replace(cfg,yandex_id_redirect_uri=base+'/auth/yandex/callback'),*rest)
    monkeypatch.setattr(local_server,'dispatch',lambda *a,**kw:dispatch(*a,deps=deps,**kw))
    monkeypatch.setattr(yandex_id,'request_json',lambda *a,**kw:{'access_token':'token','client_id':'folio-client','id':'111'})
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    jar=CookieJar();opener=build_opener(ProxyHandler({}),HTTPCookieProcessor(jar),yandex_id.NoRedirect())
    def req(path,method='GET',headers=None):
        try:return opener.open(Request(base+path,method=method,headers=headers or {}),timeout=10)
        except HTTPError as exc:return exc
    try:
        with req('/auth/yandex/start') as start:
            assert start.code==303
            q=parse_qs(urlsplit(start.headers['Location']).query)
        assert len(list(jar))==1 and next(iter(jar)).name=='folio_oauth'
        with req('/auth/yandex/callback?'+urlencode({'code':'mock','state':q['state'][0]})) as callback:
            assert callback.code==303 and callback.headers['Location']=='/'
            assert len(callback.headers.get_all('Set-Cookie'))==2
        assert len(list(jar))==1 and next(iter(jar)).name=='autodoc_session'
        with req('/api/session') as response:
            assert response.code==200
            session=json.loads(response.read())
            assert session['owner_id'].startswith('yandex-')
        with req('/api/session','DELETE',{'X-CSRF-Token':session['csrf']}) as logout:
            assert logout.code==200
        assert not list(jar)
        with req('/api/session') as response:assert response.code==401
    finally:server.shutdown();server.server_close();thread.join(timeout=3)

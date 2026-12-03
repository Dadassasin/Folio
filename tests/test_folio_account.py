# Автоматизированные проверки аккаунта и профиля.
"""Минимальные отображаемые данные профиля, совместимость сессий и публичная справка."""
from html.parser import HTMLParser
import json
from urllib.parse import urlencode
from api_autodoc import yandex_id
from api_autodoc.platform import session_response
from test_yandex_id import oauth_system, call, start
from test_platform import system, spec, data
from test_folio_login import Elements


def test_profile_from_yandex_preserved_on_refresh(oauth_system,monkeypatch):
    q,h=start(oauth_system)
    def mock(url,**kw):
        if url.endswith('/token'):return {'access_token':'secret-token'}
        return {'client_id':'folio-client','id':'111','first_name':'Анна','last_name':'Иванова','login':'anna.test','sex':'female','default_email':'private@example.com','default_avatar_id':'private-photo'}
    # Запрос токена также передаёт позиционные аргументы.
    monkeypatch.setattr(yandex_id,'request_json',lambda url,*a,**kw:mock(url,**kw))
    r=call(oauth_system,'GET','/auth/yandex/callback',headers=h,query=urlencode({'state':q['state'][0],'code':'one'}))
    assert r['statusCode']==303 and r['headers']['Location']=='/'
    h={'Cookie':r['multiValueHeaders']['Set-Cookie'][0].split(';')[0]}
    first=call(oauth_system,'GET','/api/session',headers=h);s=data(first)
    assert s['profile']=={'name':'Анна Иванова','login':'anna.test'}
    assert all(x not in first['body'] for x in ('private@example.com','private-photo','female','secret-token'))
    h={'Cookie':first['headers']['Set-Cookie'].split(';')[0]}
    assert data(call(oauth_system,'GET','/api/session',headers=h))['profile']==s['profile']
    h['Cookie']=h['Cookie'][:-1]+('0' if h['Cookie'][-1]!='0' else '1')
    assert call(oauth_system,'GET','/api/session',headers=h)['statusCode']==401


def test_server_session_and_local_login(oauth_system):
    cfg=oauth_system[0]
    r=session_response(cfg,'a'*48,'','yandex-'+'b'*64,store=oauth_system[1])
    h={'Cookie':r['headers']['Set-Cookie'].split(';')[0]}
    assert data(call(oauth_system,'GET','/api/session',headers=h))['profile']=={'name':'','login':''}
    assert call(oauth_system,'GET','/api/projects',headers=h)['statusCode']==200
    local=data(call(oauth_system,'POST','/api/session',{'token':cfg.admin_token}))
    assert local['owner_id']=='legacy' and 'profile' not in local


def test_guest_help_rendered_without_session(oauth_system):
    login=Elements(call(oauth_system,'GET','/login')['body'])
    assert 'hidden' in login.elements['application']
    for path in ['/help','/help/start','/help/openapi','/help/integration','/help/import','/help/privacy','/help/generation','/help/activity','/help/troubleshooting']:
        r=call(oauth_system,'GET',path);assert r['statusCode']==200
        d=Elements(r['body']);assert 'hidden' not in d.header
        assert 'hidden' not in d.elements['application'] and 'hidden' in d.elements['login']
        assert 'hidden' not in d.elements['guestLogin'] and 'hidden' in d.elements['accountMenu']
        assert r['headers']['Cache-Control']=='no-store'
    assert call(oauth_system,'GET','/api/projects')['statusCode']==401
    assert call(oauth_system,'GET','/api/session')['statusCode']==401
    legacy={'X-Admin-Token':oauth_system[0].admin_token}
    project=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},legacy),201)
    ident=project['api_id']
    for suffix in ('docs','docs.md','openapi'):
        assert call(oauth_system,'GET',f'/projects/{ident}/{suffix}')['statusCode']==401


def test_profile_labels_bounded_and_plain(oauth_system):
    r=session_response(oauth_system[0],'a'*48,'','yandex-'+'b'*64,{'name':'  A\u202e\n'+('Б'*300),'login':'<script>','sex':'female'},store=oauth_system[1])
    assert len(r['headers']['Set-Cookie'])<4096
    session=data(r);assert len(session['profile']['name'])==120 and '\u202e' not in session['profile']['name']
    assert session['profile']['login']=='<script>' and 'sex' not in session['profile']

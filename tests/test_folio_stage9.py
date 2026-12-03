# Автоматизированные проверки сессий и справочной системы.
import json
from api_autodoc import platform
from api_autodoc.service import dispatch
from test_platform import system


def test_session_rolling_expiry_preserves_csrf(system,monkeypatch):
    clock=[1800000000]
    monkeypatch.setattr(platform.time,'time',lambda:clock[0])
    login=dispatch('POST','/api/session',{'token':'local-test-secret'},deps=system)
    session=json.loads(login['body']); csrf=session['csrf']; cookie=login['headers']['Set-Cookie']
    assert 'Max-Age=86400' in cookie and 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
    assert session['expires_at']==clock[0]+86400
    headers={'Cookie':cookie.split(';')[0]}
    clock[0]+=86000
    renewed=dispatch('GET','/api/session',headers=headers,deps=system)
    assert renewed['statusCode']==200
    assert json.loads(renewed['body'])=={'csrf':csrf,'expires_at':clock[0]+86400}
    fresh={'Cookie':renewed['headers']['Set-Cookie'].split(';')[0]}
    clock[0]+=401
    assert dispatch('GET','/api/session',headers=headers,deps=system)['statusCode']==401
    assert dispatch('GET','/api/projects',headers=fresh,deps=system)['statusCode']==200
    assert dispatch('DELETE','/api/session',headers=fresh,deps=system)['statusCode']==403
    assert dispatch('DELETE','/api/session',headers={**fresh,'X-CSRF-Token':csrf},deps=system)['statusCode']==200
    clock[0]+=86400
    assert dispatch('GET','/api/session',headers=fresh,deps=system)['statusCode']==401


def test_help_topics_and_navigation(system):
    for key,title in [('start','О Folio'),('openapi','Спецификации API'),('integration','Прокси и ключи'),('import','Форматы импорта'),('privacy','Реальные данные и безопасность'),('generation','Генерация и версии'),('activity','Активность и статистика'),('troubleshooting','Решение проблем')]:
        reply=dispatch('GET','/help/'+key,deps=system)
        assert reply['statusCode']==200
        assert 'id="helpSearch"' in reply['body'] and title in reply['body']
        assert f'href="/help/{key}" aria-current="page"' in reply['body']
    assert dispatch('GET','/help/unknown',deps=system)['statusCode']==404
    assert 'href="/help/start"' in dispatch('GET','/',deps=system)['body']

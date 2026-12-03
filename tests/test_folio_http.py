# Автоматизированные проверки локальных HTTP-сценариев и сессий.
"""Реальный HTTP через локальный интерфейс без браузерного моста и внешних ресурсов."""
import json
import threading
from dataclasses import replace
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor, ProxyHandler
from api_autodoc import local_server
from api_autodoc.service import dispatch
from api_autodoc.config import ROOT
from api_autodoc.platform import generate_project
from test_platform import system


def test_real_http_session_csrf_documents_logout(system, monkeypatch):
    cfg,store,files,ai=system
    deps=(replace(cfg,public_documents=False),store,files,ai)
    monkeypatch.setattr(local_server,'dispatch',lambda *a,**kw:dispatch(*a,deps=deps,**kw))
    server=ThreadingHTTPServer(('127.0.0.1',0),local_server.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    jar=CookieJar();client=build_opener(ProxyHandler({}),HTTPCookieProcessor(jar))
    base=f'http://127.0.0.1:{server.server_port}'
    def req(method,path,status,body=None,csrf=None):
        headers={'Content-Type':'application/json'}
        if csrf is not None:headers['X-CSRF-Token']=csrf
        request=Request(base+path,data=json.dumps(body).encode() if body is not None else None,method=method,headers=headers)
        try:r=client.open(request,timeout=15)
        except HTTPError as e:r=e
        with r:
            raw=r.read();assert r.code==status,(method,path,r.code,raw[:500]);return raw,r.headers
    try:
        assert b'Folio' in req('GET','/',200)[0]
        req('GET','/api/session',401)
        req('POST','/api/session',403,{'token':'bad'})
        raw,h=req('POST','/api/session',200,{'token':cfg.admin_token});csrf=json.loads(raw)['csrf']
        assert 'HttpOnly' in h['Set-Cookie'] and 'SameSite=Strict' in h['Set-Cookie']
        assert len(list(jar))==1 and json.loads(req('GET','/api/session',200)[0])['csrf']==csrf
        payload={'yaml':(ROOT/'api/tasks.yaml').read_text(encoding="utf-8"),'name':'HTTP test API'}
        req('POST','/api/projects',403,payload)
        req('POST','/api/projects',403,payload,csrf='bad')
        project=json.loads(req('POST','/api/projects',201,payload,csrf)[0]);ident=project['api_id']
        assert project["name"]=="HTTP test API"
        generate_project(deps,ident)
        assert b'Tasks API' in req('GET',f'/projects/{ident}/docs',200)[0]
        req('GET',f'/projects/{ident}/docs.md',200)
        req('PATCH',f'/api/projects/{ident}',200,{'name':'Renamed'},csrf)
        req('DELETE','/api/session',403)
        req('DELETE','/api/session',200,csrf=csrf)
        assert not list(jar)
        req('GET','/api/session',401)
        req('GET',f'/projects/{ident}/docs',401)
        req('GET',f'/projects/{ident}/docs.md',401)
        req('GET',f'/api/projects/{ident}',401)
    finally:
        server.shutdown();server.server_close();thread.join(timeout=3)

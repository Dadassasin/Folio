# Выполняет базовую проверку развёрнутого облачного сервиса.
"""Проверка развёрнутого Folio через HTTPS. Запись только с --write; ИИ только с --generate.
Без перенаправлений и вывода тел ответов, URL с токенами или учётных данных.
"""
import argparse
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.parse import urlsplit, parse_qs
from cloud_common import select_env, validate_cloud


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None


class Client:
    def __init__(self, base, token):
        self.base, self.token = base, token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, expected, *, admin=False, payload=None, ingest=None):
        if not path.startswith('/') or path.startswith('//'):
            raise ValueError('Relative route required')
        headers = {'Accept': '*/*'}
        if admin: headers['X-Admin-Token'] = self.token
        if ingest: headers['X-Ingest-Key'] = ingest
        data = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try: r = self.opener.open(req, timeout=40)
        except HTTPError as exc: r = exc
        with r:
            body = r.read(4_000_001)
            if len(body)>4_000_000: raise RuntimeError('Response too large')
            if r.code not in expected: raise RuntimeError(f'Unexpected HTTP status {r.code}')
            return body, r.headers

    def obj(self, *args, **kwargs):
        return json.loads(self.request(*args, **kwargs)[0])


def smoke(client, *, oauth=False, write=False, generate=False, timeout=300):
    for path in ('/health','/login','/help/start'):
        client.request('GET',path,(200,))
    client.request('GET','/api/session',(401,))
    client.request('GET','/api/projects',(401,))
    client.request('GET','/api/projects',(200,),admin=True)
    print('PASS: Gateway, public help, protected project list and service authentication')
    if oauth:
        _, h=client.request('GET','/auth/yandex/start',(303,))
        target=urlsplit(h.get('Location',''))
        if target.scheme!='https' or target.hostname!='oauth.yandex.ru' or target.path!='/authorize':
            raise RuntimeError('Unexpected OAuth redirect')
        if parse_qs(target.query).get('redirect_uri')!=[client.base+'/auth/yandex/callback']:
            raise RuntimeError('Unexpected OAuth callback')
        if 'Secure' not in h.get('Set-Cookie','') or 'HttpOnly' not in h.get('Set-Cookie',''):
            raise RuntimeError('OAuth cookie flags missing')
        _, h=client.request('GET','/auth/yandex/callback',(303,))
        if h.get('Location')!='/login?oauth=state':raise RuntimeError('Unauthenticated callback not rejected')
        print('PASS: OAuth routes, redirect and rejection of missing state (not actual user login)')
    if not write:return
    name='Folio smoke '+uuid.uuid4().hex[:12]
    spec={'openapi':'3.0.3','info':{'title':name,'version':'1.0.0'},'paths':{'/ping':{'get':{'summary':'Check availability','responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'type':'object','properties':{'ok':{'type':'boolean'}}}}}}}}}}}
    p=client.obj('POST','/api/projects',(201,),admin=True,payload={'spec':spec,'name':name,'capture_bodies':True})
    api=p['api_id'];key=p['ingest_key'];job=None;route='/api/projects/'+api;doc='/projects/'+api
    if not __import__('re').fullmatch('[a-f0-9]{32}',api):raise RuntimeError('Invalid temporary project identifier')
    try:
        row={'request_id':uuid.uuid4().hex,'timestamp':datetime.now(timezone.utc).isoformat(),'method':'GET','path':'/ping','status_code':200,'duration_ms':20,'response_body':{'ok':True},'response_content_type':'application/json'}
        r=client.obj('POST',route+'/logs',(200,),ingest=key,payload=row)
        if r.get('imported')!=1:raise RuntimeError('Log not saved')
        if client.obj('POST',route+'/logs',(200,),ingest=key,payload=row).get('skipped')!=1:raise RuntimeError('Log duplication')
        stats=client.obj('GET',route+'/stats',(200,),admin=True)
        if stats['activity_summary']['count']!=1:raise RuntimeError('Statistics differ from test log')
        client.request('GET',doc+'/openapi',(401,))
        client.request('GET',doc+'/openapi',(200,),admin=True)
        print('PASS: temporary project, OpenAPI storage, ingestion, deduplication and statistics')
        if generate:
            j=client.obj('POST',route+'/generate',(202,),admin=True,payload={'async':True});job=j['job_id']
            deadline=time.monotonic()+timeout
            while j['status'] in ('queued','running') and time.monotonic()<deadline:
                time.sleep(2);j=client.obj('GET',route+'/runs/'+job,(200,),admin=True)
            if j['status']!='done' or j.get('ai_mode')!='yandexgpt' or j.get('ai_failures'):
                raise RuntimeError('Live AI generation did not complete')
            for suffix in ('/docs','/docs.md','/runs/'+job+'/docs','/runs/'+job+'/docs.md'):
                client.request('GET',doc+suffix,(401,))
                body,_=client.request('GET',doc+suffix,(200,),admin=True)
                if b'/ping' not in body:raise RuntimeError('Document content mismatch')
            print('PASS: live YandexGPT generation and protected current/archive HTML and Markdown')
    finally:
        try:
            if job:
                current=client.obj('GET',route+'/runs/'+job,(200,),admin=True)
                if current['status'] not in ('done','failed','canceled'):
                    client.request('POST',route+'/runs/'+job+'/cancel',(200,),admin=True,payload={})
            client.request('DELETE',route,(200,),admin=True,payload={'confirm':name})
            print('PASS: temporary project removed')
        except Exception:
            print('WARNING: temporary project cleanup incomplete; remove manually:',api)
            raise RuntimeError('Temporary project cleanup incomplete') from None


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--env-file',type=Path,required=True);p.add_argument('--write',action='store_true');p.add_argument('--generate',action='store_true');p.add_argument('--timeout',type=int,default=300);a=p.parse_args()
    if a.generate and not a.write:p.error('--generate requires --write')
    select_env(a.env_file)
    from api_autodoc.config import Config
    cfg=Config();base=validate_cloud(cfg)
    smoke(Client(base,cfg.admin_token),oauth=cfg.yandex_id_enabled,write=a.write,generate=a.generate,timeout=a.timeout)


if __name__=='__main__':
    try:main()
    except Exception as exc:raise SystemExit('FAIL: '+type(exc).__name__+'; check Gateway, service logs and temporary project') from None

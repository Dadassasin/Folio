# Автоматизированные проверки проксирования и передачи ответов.
import base64
import json
import socket
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import pytest
from test_platform import system,create,call,data
from api_autodoc.service import dispatch,cloud_handler
from api_autodoc.platform import repo,generate_project
from api_autodoc import proxy

@pytest.fixture
def upstream(system):
    seen=[]
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):self.handle_http()
        def do_POST(self):self.handle_http()
        def do_HEAD(self):self.handle_http()
        def do_DELETE(self):self.handle_http()
        def handle_http(self):
            raw=self.rfile.read(int(self.headers.get('Content-Length',0)))
            seen.append((self.command,self.path,dict(self.headers),raw))
            code=404 if self.path.startswith('/v1/missing') else 201 if self.command=='POST' else 302 if self.path.startswith('/v1/redirect') else 204 if self.command=='DELETE' else 200
            payload=b'' if code==204 else (b'\x00\xff' if self.path.startswith('/v1/binary') else json.dumps({'id':42,'title':'example','password':'never-log','other':'private'}).encode())
            self.send_response(code)
            self.send_header('Content-Type','application/octet-stream' if self.path.startswith('/v1/binary') else 'application/json')
            self.send_header('Set-Cookie','autodoc_session=evil')
            if code==302:self.send_header('Location','http://169.254.169.254/')
            self.send_header('Content-Length',str(len(payload)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(payload)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    deps=(replace(system[0],proxy_local_port=server.server_port),*system[1:])
    project=create(deps,base_url=f'http://127.0.0.1:{server.server_port}/v1',capture_bodies=True,body_fields=['id','title','password'])
    path='/api/projects/'+project['api_id'];data(call(deps,'PATCH',path,{'proxy_enabled':True}))
    try:yield deps,project,seen
    finally:server.shutdown();server.server_close();thread.join()


def invoke(deps,p,method,path,raw=b'',query='',headers=None):
    return dispatch(method,'/proxy/'+p['api_id']+path,headers={'X-Folio-Proxy-Key':p['ingest_key'],**(headers or {})},deps=deps,raw_body=raw,query=query)


def test_real_upstream_forwarding_and_examples(upstream):
    deps,p,seen=upstream
    raw=b'{"title":"create","password":"secret"}'
    r=invoke(deps,p,'POST','/users/42',raw,'x=1&x=2',{'Content-Type':'application/json','Authorization':'Bearer original','Cookie':'autodoc_session=secret','X-Admin-Token':'internal','X-Api-Key':'external'})
    assert r['statusCode']==201 and r['headers']['X-Folio-Log']=='saved'
    assert json.loads(base64.b64decode(r['body']))['password']=='never-log'
    method,path,h,actual=seen[0];h={k.lower():v for k,v in h.items()}
    assert (method,path,actual)==('POST','/v1/users/42?x=1&x=2',raw)
    assert h['authorization']=='Bearer original' and h['x-api-key']=='external'
    assert not {'cookie','x-admin-token','x-folio-proxy-key'}&h.keys()
    assert 'set-cookie' not in r['headers']
    logs=repo(deps[1]).list('logs',p['api_id']);assert len(logs)==1 and logs[0]['path']=='/v1/users/42'
    assert json.loads(logs[0]['request_json'])=={'title':'create','password':'[REDACTED]'}
    assert json.loads(logs[0]['response_json'])=={'id':42,'title':'example','password':'[REDACTED]'}
    r=invoke(deps,p,'GET','/users/42');assert r['statusCode']==200
    r=invoke(deps,p,'GET','/missing');assert r['statusCode']==404
    stats=data(call(deps,'GET','/api/projects/'+p['api_id']+'/stats'));assert any(x['count']==1 for x in stats['endpoints'])
    result=generate_project(deps,p['api_id']);assert result


def test_binary_redirect_head_and_no_key(upstream):
    deps,p,seen=upstream
    assert invoke(deps,p,'GET','/binary',headers={'X-Folio-Proxy-Key':'bad'})['statusCode']==403 and not seen
    r=invoke(deps,p,'GET','/binary');assert base64.b64decode(r['body'])==b'\x00\xff' and r['headers']['Content-Disposition']=='attachment'
    r=invoke(deps,p,'GET','/redirect');assert r['statusCode']==302 and 'location' not in r['headers'] and len(seen)==2
    r=invoke(deps,p,'HEAD','/users/42');assert r['statusCode']==200 and r['body']==''
    assert invoke(deps,p,'DELETE','/users/42')['statusCode']==204
    for path in ('/../secret','/%2e%2e/secret','/%252e%252e/secret','//other','/%5csecret'):
        assert invoke(deps,p,'GET',path)['statusCode']==400
    assert invoke(deps,p,'POST','/users',b'x'*(proxy.MAX_PAYLOAD+1))['statusCode']==413
    assert len(seen)==4


def test_cloud_event_and_disable(upstream,monkeypatch):
    deps,p,seen=upstream
    monkeypatch.setattr('api_autodoc.service.dependencies',lambda:deps)
    r=cloud_handler({'httpMethod':'POST','url':'/proxy/'+p['api_id']+'/users/42','headers':{'X-Folio-Proxy-Key':p['ingest_key'],'Content-Type':'application/octet-stream'},'body':base64.b64encode(b'\x00\xff').decode(),'isBase64Encoded':True,'multiValueQueryStringParameters':{'x':['1','2']}},None)
    assert r['statusCode']==201 and seen[0][1].endswith('?x=1&x=2') and seen[0][3]==b'\x00\xff'
    data(call(deps,'PATCH','/api/projects/'+p['api_id'],{'base_url':'https://example.com'}))
    assert invoke(deps,p,'GET','/users/42')['statusCode']==403


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.3','169.254.169.254','100.64.0.1','192.168.0.1','224.0.0.1','0.0.0.0'])
def test_dns_private_and_special_rejected(monkeypatch,address):
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,443))])
    with pytest.raises(ValueError):proxy.resolve_target('example.com',443,False)


def test_dns_mixed_rejected(monkeypatch):
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443)),(socket.AF_INET,socket.SOCK_STREAM,6,'',('10.0.0.1',443))])
    with pytest.raises(ValueError):proxy.resolve_target('example.com',443,False)


def test_gateway_configuration():
    import yaml
    from api_autodoc.config import ROOT
    for name in ('infrastructure/gateway.template.yaml','tests/fixtures/gateway.example.yaml'):
        paths=yaml.safe_load((ROOT/name).read_text(encoding="utf-8"))['paths']
        assert set(paths['/proxy/{api_id}/{proxy_path+}'])=={'parameters',*{x.lower() for x in proxy.METHODS}}


def test_local_http_adapter(upstream,monkeypatch):
    from api_autodoc.local_server import Handler
    from urllib.request import Request,urlopen
    deps,p,seen=upstream
    monkeypatch.setattr('api_autodoc.service.dependencies',lambda:deps)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        url=f'http://127.0.0.1:{server.server_port}/proxy/{p["api_id"]}/users/42?x=1&x=2'
        req=Request(url,data=b'{"title":"HTTP test"}',headers={'X-Folio-Proxy-Key':p['ingest_key'],'Content-Type':'application/json'},method='POST')
        with urlopen(req,timeout=5) as r:
            assert r.status==201 and r.headers['X-Folio-Log']=='saved' and json.loads(r.read())['id']==42
        assert seen[0][1]=='/v1/users/42?x=1&x=2'
        assert len(repo(deps[1]).list('logs',p['api_id']))==1
    finally:server.shutdown();server.server_close();thread.join()

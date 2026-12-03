# Автоматизированные проверки загрузки спецификаций и ссылок.
import json
import pytest
from api_autodoc import spec_download
from api_autodoc.analyzer import parse_spec
from api_autodoc.contract import compare_specs
from test_platform import system, call, data, create, spec


def root(ref=None):
    doc={'openapi':'3.0.3','info':{'title':'Remote','version':'1.0'},'paths':{'/items':{'get':{'responses':{'200':{'description':'OK'}}}}}}
    if ref:doc['paths']['/items']['get']['responses']['200']['content']={'application/json':{'schema':{'$ref':ref}}}
    return json.dumps(doc).encode()


def test_fetch_bundle_and_create(system,monkeypatch):
    url='https://example.org/api/openapi.json'; child='https://example.org/api/item.json'
    calls=[]
    def download(cfg,uri,remaining,deadline):
        calls.append(uri)
        return {url:root('item.json'),child:b'{"type":"object","properties":{"name":{"type":"string"}}}'}[uri]
    monkeypatch.setattr(spec_download,'download',download)
    r=data(call(system,'POST','/api/spec/fetch',{'url':url}))
    assert calls==[url,child] and r['related_count']==1
    p=data(call(system,'POST','/api/projects',{'yaml':r['yaml'],'source_url':r['source_url']}),201)
    assert p['name']=='Remote' and p['endpoint_count']==1


@pytest.mark.parametrize('url',['http://example.org/openapi.json','https://127.0.0.1/openapi','https://169.254.169.254/latest','https://example.org:444/a','https://user:pass@example.org/a','https://example.org/a?token=x'])
def test_unsafe_url_never_downloaded(system,monkeypatch,url):
    monkeypatch.setattr(spec_download,'download',lambda *a:pytest.fail('network called'))
    data(call(system,'POST','/api/spec/fetch',{'url':url}),400)


def test_cross_origin_ref_blocked(system,monkeypatch):
    calls=[]
    def download(cfg,url,*args):
        calls.append(url);return root('https://other.example.org/schema.json')
    monkeypatch.setattr(spec_download,'download',download)
    data(call(system,'POST','/api/spec/fetch',{'url':'https://example.org/openapi.json'}),400)
    assert len(calls)==1


def test_restore_as_new_version(system):
    p=create(system);base='/api/projects/'+p['api_id'];old=p['active_spec_id']
    v=data(call(system,'POST',base+'/spec',{'spec':spec('New','/new'),'expected_spec_id':old}))
    r=data(call(system,'POST',base+'/spec/restore-draft',{'spec_id':old}))
    preview=data(call(system,'POST',base+'/spec/preview',r))
    assert 'GET /new/me' in preview['comparison']['removed']
    restored=data(call(system,'POST',base+'/spec',{**r,'expected_spec_id':v['spec_id']}))
    assert restored['spec_id'] not in (old,v['spec_id'])
    assert len(data(call(system,'GET',base+'/spec/versions'))['versions'])==3
    data(call(system,'POST',base+'/spec',{**r,'expected_spec_id':old}),409)
    other=create(system)
    data(call(system,'POST','/api/projects/'+other['api_id']+'/spec/restore-draft',{'spec_id':old}),404)


def test_compare_required_parameter():
    old=json.loads(root());new=json.loads(root());new['paths']['/items']['get']['parameters']=[{'in':'query','name':'limit','required':True,'schema':{'type':'integer'}}]
    c=compare_specs(parse_spec(json.dumps(old).encode()),parse_spec(json.dumps(new).encode()))
    assert c['changed']==['GET /items'] and c['details'][0]['fields']==['Параметры']
    assert 'limit' in c['potential_breaking'][0]['reason']


def test_pinned_dns_rejects_private(system,monkeypatch):
    monkeypatch.setattr('api_autodoc.proxy.socket.getaddrinfo',lambda *a,**k:[(2,1,6,'',('10.0.0.1',443))])
    monkeypatch.setattr(spec_download,'PinnedHTTPS',lambda *a:pytest.fail('connection opened'))
    data(call(system,'POST','/api/spec/fetch',{'url':'https://example.org/a'}),400)

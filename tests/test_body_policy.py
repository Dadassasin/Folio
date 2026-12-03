# Автоматизированные проверки фильтрации тел запросов и ответов.
import json
from dataclasses import replace
import threading
import pytest
from api_autodoc.analyzer import parse_spec
from api_autodoc.body_policy import filter_body
from api_autodoc.ai import description_input
from api_autodoc.platform import repo, create_project, ingest, analyze
from api_autodoc.generation_jobs import clean_snapshot
from test_platform import system, call, data, log


def detail(schema):
    return {'content_type':'application/json','schema':schema}


def obj(**properties):
    return {'type':'object','properties':properties}


STR={'type':'string'}
INT={'type':'integer'}


def test_direction_status_nested_and_secrets():
    schema=obj(id=INT, title=STR, password=STR, email=STR, extra={'type':'string','format':'password'},
               nested=obj(public=STR, token=STR), items={'type':'array','items':obj(id=INT,secret=STR)},
               readonly={**STR,'readOnly':True}, writeonly={**STR,'writeOnly':True},
               marked={**STR,'x-sensitive':True}, misc=STR)
    ep={'request_details':detail(schema),'response_details':[{'status':'201','body':detail(schema)},
        {'status':'4XX','body':detail(obj(error=STR))}]}
    value={'id':7,'title':'ok','password':'secret1','email':'a@b.com','extra':'secret2',
           'nested':{'public':'yes','token':'secret3','unknown':1},'items':[{'id':4,'secret':'secret4'}],
           'readonly':'read','writeonly':'write','marked':'secret5','misc':'Bearer abcdef','unknown':'no'}
    expected={'id':7,'title':'ok','nested':{'public':'yes'},'items':[{'id':4}],'misc':'[REDACTED]'}
    assert filter_body(value,ep,201,'request')=={**expected,'writeonly':'write'}
    assert filter_body(value,ep,201,'response')=={**expected,'readonly':'read'}
    assert filter_body({'error':'missing','id':7},ep,404,'response')=={'error':'missing'}
    assert filter_body(value,ep,500,'response') is None
    assert filter_body(value,None,201,'response') is None


def test_ambiguous_schema_and_unknown_properties():
    schema={'oneOf':[obj(shared=STR,a=STR),obj(shared=STR,b=STR)]}
    ep={'request_details':detail(schema)}
    assert filter_body({'shared':'ok','a':'A','b':'B'},ep,200,'request')=={'shared':'ok'}
    ep['request_details']=detail({'type':'object','additionalProperties':True})
    assert filter_body({'undocumented':'secret'},ep,200,'request') is None


def test_ref_privacy_and_compositions():
    spec={'openapi':'3.1.0','info':{'title':'Test','version':'1'},'components':{'schemas':{'S':STR}},'paths':{
        '/x':{'post':{'requestBody':{'content':{'application/json':{'schema':obj(
            visible={'$ref':'#/components/schemas/S'}, hidden={'$ref':'#/components/schemas/S','x-sensitive':True},
            unknown={'$ref':'https://example.com/schema'}, mixed={'allOf':[obj(a=STR),obj(a={**STR,'x-secret':True},b=STR)]})}}},
            'responses':{'200':{'description':'OK'}}}}}}
    ep=parse_spec(json.dumps(spec).encode())['endpoints'][0]
    assert filter_body({'visible':'ok','hidden':'never','unknown':'never','mixed':{'a':'never','b':'yes'}},ep,200,'request')=={'visible':'ok','mixed':{'b':'yes'}}


def test_actual_proxy_storage_and_generation_snapshot(system):
    from examples.tasks_app import create_server
    from api_autodoc.config import ROOT
    from api_autodoc.service import dispatch
    server=create_server(0,'tasks-auto');thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    deps=(replace(system[0],proxy_local_port=server.server_port),*system[1:])
    try:
        p=create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding="utf-8"), 'capture_bodies':True,'base_url':f'http://127.0.0.1:{server.server_port}'},'tasks-auto')
        assert p['body_fields']==[]
        data(call(deps,'PATCH','/api/projects/tasks-auto',{'proxy_enabled':True}))
        result=dispatch('POST','/proxy/tasks-auto/tasks',headers={'X-Folio-Proxy-Key':p['ingest_key'],'Content-Type':'application/json'},deps=deps,raw_body=b'{"title":"Auto example","unknown":"not stored","password":"never stored"}')
        assert result['statusCode']==201 and result['headers']['X-Folio-Log']=='saved'
        rows=repo(deps[1]).list('logs','tasks-auto');assert len(rows)==1
        assert json.loads(rows[0]['request_json'])=={'title':'Auto example'}
        assert json.loads(rows[0]['response_json'])['completed'] is False
        snapshot=clean_snapshot(deps,'tasks-auto');ep=next(e for e in snapshot['doc']['endpoints'] if e['method']=='POST')
        assert ep['examples'][0]['request']=={'title':'Auto example'}
        assert description_input(ep)['examples'][0]['request']=={'title':'Auto example'}
        data(call(deps,'PATCH','/api/projects/tasks-auto',{'capture_bodies':False}))
        assert json.loads(data(call(deps,'GET','/api/projects/tasks-auto/logs'))['logs'][0]['request_json']) is None
    finally:
        server.shutdown();server.server_close();thread.join()

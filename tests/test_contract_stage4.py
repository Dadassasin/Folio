# Автоматизированные проверки проверки соответствия OpenAPI.
import json
import pytest
from test_platform import system,call,data,log
from test_analytics_update import request
from api_autodoc.platform import ingest,repo,analyze,update_spec
from api_autodoc.contract_check import check_schema
from api_autodoc.ai import description_input
from api_autodoc.generator import render_html,render_markdown
from api_autodoc.proxy import contract_input


def spec(version='3.0.3'):
    return {'openapi':version,'info':{'title':'Contract API','version':'1'},'components':{'schemas':{'Task':{'type':'object','required':['id','completed','secret'],'properties':{'id':{'type':'integer'},'completed':{'type':'boolean'},'secret':{'type':'string'}},'additionalProperties':False}}},'paths':{'/users/{id}':{'get':{'responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'$ref':'#/components/schemas/Task'}}}},'4XX':{'description':'Error'}}},'post':{'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object','required':['name'],'properties':{'name':{'type':'string','minLength':2}}}}}},'responses':{'201':{'description':'Created'}}}}}}


def project(system,enabled=True):return data(call(system,'POST','/api/projects',{'spec':spec(),'capture_bodies':enabled}),201)


def test_pre_filter_checks_and_aggregation(system):
    p=project(system);aid=p['api_id'];raw={'id':1,'completed':'yes','secret':'dont-retain-actual-value','unknown-private-key':'sensitive'}
    assert ingest(system,aid,[log('bad',response_body=raw),log('good',response_body={'id':2,'completed':True,'secret':'another-secret'})])['imported']==2
    rows=repo(system[1]).list('logs',aid);bad=next(r for r in rows if r['request_id']=='bad')
    assert 'dont-retain-actual-value' not in json.dumps(bad) and 'unknown-private-key' not in json.dumps(bad)
    assert {'type','additionalProperties'}=={i['code'] for i in bad['contract_check']['issues']}
    assert any(i['path']=='$.completed' for i in bad['contract_check']['issues'])
    stats=request(system,p,'stats');assert stats['contract_summary']['counts']=={'violation':1,'partial':1}
    assert request(system,p,'stats','q=bad')['contract_summary']['counts']=={'violation':1}
    _,_,doc,_=analyze(system,aid);ep=next(e for e in doc['endpoints'] if e['method']=='GET')
    assert any('Несовпадение типа' in x['text'] for x in description_input(ep)['observed_facts'])
    assert 'Несовпадение типа' in render_html(doc,'OpenAPI') and 'Несовпадение типа' in render_markdown(doc)
    assert 'Соответствие OpenAPI' not in render_html(doc,'OpenAPI') and 'Соответствие OpenAPI' not in render_markdown(doc)
    assert 'Покрытие методов запросами' not in render_html(doc,'OpenAPI') and 'Покрытие методов запросами' not in render_markdown(doc)


def test_unknown_and_historical_versions(system):
    p=project(system);aid=p['api_id'];ingest(system,aid,[log('one',response_body={'completed':'yes'})]);r=repo(system[1]);old=r.get('logs',aid,'one');assert old['contract_check']['state']=='violation'
    legacy={**old,'request_id':'legacy'};legacy.pop('contract_check');r.transaction(lambda tx:tx.put('logs',aid,legacy,'legacy'))
    update_spec(system,aid,{'spec':spec()})
    rows=request(system,p,'logs')['logs'];assert {x['contract_check']['reason'] for x in rows}=={'legacy','changed'}
    assert request(system,p,'stats')['contract_summary']['counts']=={'unknown':2}


def test_metadata_only_and_proxy_errors(system):
    p=project(system,False);aid=p['api_id'];ingest(system,aid,[log('bad',status_code=503),log('unknown',path='/unlisted'),log('range',status_code=404)])
    ingest(system,aid,[log('transport',status_code=504)],source='proxy',proxy_error='timeout')
    checks={r['request_id']:r['contract_check'] for r in request(system,p,'logs')['logs']}
    assert checks['bad']['issues'][0]['code']=='status' and checks['unknown']['issues'][0]['code']=='route'
    assert checks['range']['state']=='partial' and checks['transport']['issues']==[]
    _,_,doc,_=analyze(system,aid);ep=next(e for e in doc['endpoints'] if e['method']=='GET')
    assert '504' not in ep['observed_status_counts']


def test_proxy_presence_mime_and_invalid_json(system):
    p=project(system);aid=p['api_id']
    for name,req,res in [('absent',b'',b''),('invalid',b'{invalid',b''),('mime',b'x',b''),('ok',b'{"name":"ok"}',b'')]:
        mime='text/plain' if name=='mime' else 'application/json'
        inp={'request':contract_input(req,{'content-type':mime}),'response':contract_input(res,{})}
        assert ingest(system,aid,[log(name,method='POST',status_code=201)],source='proxy',contract_inputs=inp)['imported']==1
    checks={r['request_id']:r['contract_check'] for r in request(system,p,'logs')['logs']}
    assert checks['absent']['issues'][0]['code']=='required_body';assert checks['invalid']['issues'][0]['code']=='invalid_json';assert checks['mime']['issues'][0]['code']=='media';assert checks['ok']['state']=='valid'


@pytest.mark.parametrize('version',['3.0.3','3.1.0'])
def test_schema_keywords(version):
    root={'openapi':version}
    schema={'type':'array','items':{'type':'object','required':['id','state'],'properties':{'id':{'type':'integer','minimum':1},'state':{'type':'string','enum':['ready']},'time':{'type':'string','format':'date-time'}}}}
    errs,why=check_schema([{'id':0,'state':'other','time':'oops'},{}],schema,root,'response')
    assert not why and {'minimum','enum','format','required'}<={e['code'] for e in errs}
    assert any(e['path']=='$[].id' for e in errs)


def test_nullable_readonly_and_writeonly():
    root={'openapi':'3.0.3'};schema={'type':'object','required':['id','password','title'],'properties':{'id':{'type':'integer','readOnly':True},'password':{'type':'string','writeOnly':True},'title':{'type':'string','nullable':True}}}
    assert check_schema({'password':'secret','title':None},schema,root,'request')==([], '')
    assert check_schema({'id':2,'title':None},schema,root,'response')==([], '')


def test_no_remote_references_and_unchecked_patterns():
    root={'openapi':'3.1.0'}
    for schema in ({'$ref':'https://example.invalid/schema'},{'type':'string','pattern':'(a+)+$'},{'$ref':'#/recursive'}):
        root['recursive']={'$ref':'#/recursive'}
        assert check_schema('aaaa',schema,root,'request')==(None,'unsupported')


def test_alternative_schemas_and_status_selection():
    root={'openapi':'3.1.0'};s={'oneOf':[{'type':'integer'},{'type':'string','minLength':3}]}
    assert check_schema(2,s,root,'response')==([], '')
    assert check_schema('ab',s,root,'response')[0][0]['code']=='oneOf'

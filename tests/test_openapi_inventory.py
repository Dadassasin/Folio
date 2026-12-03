# Автоматизированные проверки серверов и операций OpenAPI.
import json
from api_autodoc.analyzer import parse_spec, calculate
from api_autodoc.contract import curl_example, valid_base
from api_autodoc.generator import render_html, render_markdown
from test_platform import system, call, data


def raw(servers=None):
    value={'openapi':'3.1.0','info':{'title':'Inventory','version':'1.0','contact':{'name':'Support'}},'paths':{'/a':{'get':{'responses':{'200':{'description':'OK'}}}},'/b':{'get':{'responses':{'200':{'description':'OK'}}}}}}
    if servers is not None:value['servers']=servers
    return value


def test_multiple_root_servers_require_choice_and_persist(system):
    doc=raw([{'url':'https://prod.example.test/v1','description':'Production'},{'url':'https://stage.example.test/v1'}])
    preview=data(call(system,'POST','/api/spec/validate',{'spec':doc}))
    assert preview['base_url']==''
    assert [s['methods'] for s in preview['server_inventory']['candidates']]==[2,2]
    project=data(call(system,'POST','/api/projects',{'spec':doc,'base_url':'https://stage.example.test/v1'}),201)
    assert project['base_url']=='https://stage.example.test/v1'
    assert data(call(system,'GET','/api/projects/'+project['api_id']))['server_inventory']==preview['server_inventory']


def test_method_and_path_server_precedence_and_variables():
    doc=raw([{'url':'https://root.example.test'}])
    doc['paths']['/a']['servers']=[{'url':'https://path.example.test'}]
    doc['paths']['/a']['get']['servers']=[{'url':'https://{region}.example.test/{version}','variables':{'region':{'default':'eu','enum':['eu','us']},'version':{'default':'v2'}}}]
    doc['paths']['/b']['servers']=[{'url':'https://eu.example.test/v2'}]
    spec=parse_spec(json.dumps(doc));inventory=spec['server_inventory']
    assert inventory['recommended_url']=='https://eu.example.test/v2'
    assert spec['endpoints'][0]['servers'][0]['template']=='https://{region}.example.test/{version}'
    assert 'https://eu.example.test/v2/a' in curl_example(spec['endpoints'][0])


def test_invalid_relative_and_unresolved_server_addresses():
    doc=raw([{'url':'/v2'},{'url':'https://{region}.example.test','variables':{'region':{'default':'eu','enum':['us']}}},{'url':'https://user:pass@example.test'}])
    spec=parse_spec(json.dumps(doc));assert not spec['server_inventory']['candidates'];assert all(not x['usable'] for x in spec['servers'])
    assert not valid_base('https://example.test:99999') and not valid_base('https://example.test/?')


def test_path_refs_and_additional_contract_rendering():
    doc=raw([{'url':'https://api.example.test'}]);doc['components']={'pathItems':{'Reusable':{'get':{'operationId':'readInventory','externalDocs':{'url':'https://docs.example.test'},'parameters':[{'name':'filter','in':'query','content':{'application/json':{'schema':{'type':'object'}}}}],'responses':{'200':{'description':'OK','links':{'next':{'operationId':'readInventory'}},'headers':{'X-Test':{'schema':{'type':'string'}}}}}}}}}
    doc['paths']['/a']={'$ref':'#/components/pathItems/Reusable'};doc['webhooks']={'inventoryChanged':{'post':{'responses':{'200':{'description':'OK'}}}}}
    spec=parse_spec(json.dumps(doc));ep=spec['endpoints'][0];assert ep['operation_id']=='readInventory';assert ep['parameters'][0]['content']['content_type']=='application/json';assert ep['parameters'][0]['style']=='form'
    model=calculate(spec,[]);html=render_html(model,'Без ИИ');md=render_markdown(model)
    for value in ('readInventory','inventoryChanged','X-Test','docs.example.test','Support'):
        assert value in html and value in md


def test_openapi_32_additional_operations_and_warning():
    doc=raw();doc['openapi']='3.2.0';doc['paths']['/a']['query']={'responses':{'200':{'description':'OK'}}};doc['paths']['/a']['additionalOperations']={'PURGE':{'responses':{'200':{'description':'OK'}}}}
    spec=parse_spec(json.dumps(doc));assert {'QUERY','PURGE'} <= {e['method'] for e in spec['endpoints']};assert any('не поддерживаются транспортом' in x for x in spec['compatibility']['warnings'])


def test_webhooks_only_contract():
    spec=parse_spec(json.dumps({'openapi':'3.1.0','info':{'title':'Events','version':'1'},'webhooks':{'changed':{'post':{'responses':{'200':{'description':'OK'}}}}}}));assert not spec['endpoints'] and 'changed' in spec['webhooks']


def test_source_url_resolves_relative_servers_and_is_versioned(system):
    doc=raw([{'url':'../v2'}]);origin='https://service.example.test/specs/openapi.yaml'
    preview=data(call(system,'POST','/api/spec/validate',{'spec':doc,'source_url':origin}))
    assert preview['base_url']=='https://service.example.test/v2'
    project=data(call(system,'POST','/api/projects',{'spec':doc,'source_url':origin}),201)
    detail=data(call(system,'GET','/api/projects/'+project['api_id']))
    assert detail['source_url']==origin and detail['base_url']==preview['base_url']
    assert detail['server_inventory']==preview['server_inventory']
    spec=parse_spec(json.dumps(raw()),origin);assert spec['server_inventory']['recommended_url']=='https://service.example.test'


def test_ai_input_omits_static_values_but_retains_structure():
    from api_autodoc.ai import description_input
    doc=raw();doc['paths']['/a']['get']['operationId']='readData';doc['paths']['/a']['get']['responses']['200']['content']={'application/json':{'schema':{'type':'object','properties':{'default':{'type':'string','default':'PRIVATE_STATIC'},'password':{'type':'string','example':'PRIVATE_EXAMPLE'}}},'example':{'password':'PRIVATE_BODY'}}}
    ep=parse_spec(json.dumps(doc))['endpoints'][0];payload=description_input(ep)
    text=json.dumps(payload);assert 'PRIVATE_STATIC' not in text and 'PRIVATE_EXAMPLE' not in text and 'PRIVATE_BODY' not in text
    assert 'readData' in text and 'password' in text and 'default' in payload['response_details'][0]['body']['schema']['properties']


def test_variable_enum_choices_use_declared_default():
    spec=parse_spec(json.dumps(raw([{'url':'https://{region}.example.test/{version}','variables':{'region':{'default':'eu','enum':['eu','us']},'version':{'default':'v1','enum':['v1','v2']}}}])))
    inventory=spec['server_inventory'];assert inventory['recommended_url']=='https://eu.example.test/v1'
    assert {s['url'] for s in inventory['candidates']}=={'https://eu.example.test/v1','https://eu.example.test/v2','https://us.example.test/v1','https://us.example.test/v2'}
    assert all(s['covers_all'] for s in inventory['candidates'])
    assert parse_spec(json.dumps(raw([{'url':'//other.example.test/v2'}])),'https://source.example.test/openapi.yaml')['server_inventory']['recommended_url']=='https://other.example.test/v2'

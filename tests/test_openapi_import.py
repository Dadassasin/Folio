# Автоматизированные проверки импорта OpenAPI и Swagger.
import json
import pytest
from api_autodoc.analyzer import parse_spec
from api_autodoc.openapi_import import bundle_documents
from test_platform import system, call, data


def contract(version='3.1.0'):
    return {'openapi':version,'info':{'title':'External','version':'1'},'paths':{'/data':{'get':{'responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'$ref':'schemas/item.yaml#/Item'}}}}}}}}}


def test_swagger_body_response_security_and_servers():
    doc={'swagger':'2.0','info':{'title':'Legacy','version':'1'},'host':'api.example.test','basePath':'/v2','schemes':['https'],'consumes':['application/json'],'produces':['application/json'],'securityDefinitions':{'basic':{'type':'basic'}},'security':[{'basic':[]}],'definitions':{'Item':{'type':'object','properties':{'id':{'type':'integer'}}}},'parameters':{'Input':{'name':'item','in':'body','required':True,'schema':{'$ref':'#/definitions/Item'}}},'paths':{'/items':{'post':{'parameters':[{'$ref':'#/parameters/Input'},{'name':'tags','in':'query','type':'array','items':{'type':'string'},'collectionFormat':'multi'}],'responses':{'200':{'description':'OK','schema':{'$ref':'#/definitions/Item'}}}}}}}
    result=parse_spec(json.dumps(doc));ep=result['endpoints'][0]
    assert result['compatibility']['source_version']=='2.0'
    assert result['server_inventory']['recommended_url']=='https://api.example.test/v2'
    assert ep['request_details']['schema']['properties']['id']['type']=='integer'
    assert ep['response_details'][0]['body']['schema']['properties']['id']['type']=='integer'
    assert ep['security_options'][0][0]['scheme']=='basic'
    assert ep['parameters'][0]['explode'] is True


def test_swagger_form_upload_and_oauth2():
    doc={'swagger':'2.0','info':{'title':'Upload','version':'1'},'securityDefinitions':{'oauth':{'type':'oauth2','flow':'application','tokenUrl':'https://auth.example.test/token','scopes':{'write':'Write'}}},'paths':{'/upload':{'post':{'consumes':['multipart/form-data'],'parameters':[{'name':'image','in':'formData','type':'file','required':True}],'responses':{'200':{'description':'OK'}},'security':[{'oauth':['write']}]}}}}
    spec=parse_spec(json.dumps(doc));ep=spec['endpoints'][0]
    assert ep['request_details']['schema']['properties']['image']=={'type':'string','format':'binary','x-sensitive':True}
    assert ep['request_details']['schema']['required']==['image']
    assert 'clientCredentials' in spec['security_schemes']['oauth']['flows']


def test_bundle_nested_and_persisted(system):
    doc=contract();files={'schemas/item.yaml':'Item:\n  type: object\n  properties:\n    name: {$ref: "../types.yaml#/Name"}\n    next: {$ref: "#/Item"}\n','types.yaml':'Name: {type: string}'}
    body={'spec':doc,'related_files':files}
    preview=data(call(system,'POST','/api/spec/validate',body))
    assert not any('Внешние $ref' in w for w in preview['compatibility']['warnings'])
    p=data(call(system,'POST','/api/projects',body),201)
    from api_autodoc.platform import load_spec,get_project,repo
    meta,spec=load_spec(system,get_project(repo(system[1]),p['api_id']))
    props=spec['endpoints'][0]['response_details'][0]['body']['schema']['properties']
    assert props['name']['type']=='string'
    assert json.loads(system[2].get(meta['object_key']))['x-folio-bundle']
    assert 'next' in props


def test_absolute_refs_require_explicit_files_no_network(monkeypatch):
    import socket
    def no_network(*a,**kw):raise AssertionError('Network forbidden')
    monkeypatch.setattr(socket,'getaddrinfo',no_network)
    doc=contract();doc['paths']['/data']['get']['responses']['200']['content']['application/json']['schema']['$ref']='https://schemas.example.test/item.yaml#Item'
    bundled=bundle_documents(doc,{'https://schemas.example.test/item.yaml':'type: object\n$anchor: Item\nproperties: {value: {type: integer}}'})
    spec=parse_spec(json.dumps(bundled));assert spec['endpoints'][0]['response_details'][0]['body']['schema']['properties']['value']['type']=='integer'
    with pytest.raises(ValueError,match='Не приложен'):bundle_documents(doc,{'other.yaml':'type: string'})


@pytest.mark.parametrize('badref',['file:///etc/passwd','http://169.254.169.254/latest/meta-data','https://127.0.0.1/private.yaml'])
def test_unprovided_unsafe_external_refs_rejected(badref):
    doc=contract();doc['paths']['/data']['get']['responses']['200']['content']['application/json']['schema']['$ref']=badref
    with pytest.raises(ValueError,match='Не приложен'):bundle_documents(doc,{'schema.yaml':'type: string'})


def test_validation_diagnostics_and_strict_reject(system):
    doc=contract();doc['paths']['/data/{id}']=doc['paths'].pop('/data')
    r=data(call(system,'POST','/api/spec/validate',{'spec':doc}))
    assert r['compatibility']['validation']['status']=='invalid'
    assert any('path-параметр' in e['message'] for e in r['compatibility']['validation']['errors'])
    assert call(system,'POST','/api/projects',{'spec':doc,'strict_validation':True})['statusCode']==400


def test_json_schema_meta_validation(system):
    doc=contract();doc['paths']['/data']['get']['responses']['200']['content']['application/json']['schema']={'type':'unknown-kind'}
    r=data(call(system,'POST','/api/spec/validate',{'spec':doc}))
    assert r['compatibility']['validation']['status']=='invalid'
    assert r['compatibility']['validation']['schema_engine']=='draft-2020-12-meta-schema'


def test_32_media_type_ref_and_item_schema():
    doc=contract('3.2.0');doc['components']={'mediaTypes':{'Events':{'itemSchema':{'type':'object','properties':{'id':{'type':'integer'}}},'description':'Stream'}}}
    doc['paths']['/data']['get']['responses']['200']['content']={'application/jsonl':{'$ref':'#/components/mediaTypes/Events'}}
    ep=parse_spec(json.dumps(doc))['endpoints'][0];body=ep['response_details'][0]['body']
    assert body['itemSchema']['properties']['id']['type']=='integer'
    assert body['description']=='Stream'


def test_related_scopes_fail_closed():
    with pytest.raises(ValueError,match=r'\$id'):
        bundle_documents(contract(),{'schemas/item.yaml':'Item: {$id: "https://example.test/a", type: string}'})

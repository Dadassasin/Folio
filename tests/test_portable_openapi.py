# Проверяет полный цикл переносимой документации без доступа к удалённому проекту.
import copy
import json
import yaml
from test_platform import system, call, data, log
from api_autodoc.platform import generate_project, repo
from api_autodoc.service import dispatch
from api_autodoc.ai import description_input

SPEC={'openapi':'3.0.3','info':{'title':'Users','version':'1.0','description':'Original API'},'servers':[{'url':'https://api.example.com'}],
      'paths':{'/users/{id}':{'get':{'summary':'Get user','description':'Original method','parameters':[{'name':'id','in':'path','required':True,'schema':{'type':'integer'}}],
      'responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'type':'object','properties':{'title':{'type':'string'}}}}}}}}}}}

class FakeAI:
    enabled=True
    model='test'
    folder='test'
    calls=0
    inputs=[]
    def describe_metered(self, ep):
        self.calls+=1
        self.inputs.append(copy.deepcopy(ep))
        targets=description_input(ep)['editorial_targets']
        return {'description':'Описание метода номер '+str(self.calls)+'.','source':'yandexgpt','input_tokens':100,'output_tokens':20,
                'api_overview':'Общее описание от модели.',
                'enrichment':{key:[{'ref':t['ref'],'description':text} for t in targets[key]] for key,text in
                    [('parameters','Идентификатор пользователя.'),('responses','Получен ответ.'),('response_fields','Название пользователя.')]}}

def create_generated(system):
    ai=FakeAI();ai.inputs=[];system=(*system[:3],ai)
    p=data(call(system,'POST','/api/projects',{'spec':SPEC,'capture_bodies':True,'body_fields':['title']}),201)
    ident=p['api_id'];data(call(system,'POST','/api/projects/'+ident+'/logs',log(response_body={'title':'PRIVATE_SAMPLE_VALUE'})))
    generate_project(system,ident)
    return system,p

def export(system,ident):
    response=call(system,'GET','/projects/'+ident+'/openapi?enriched=1')
    assert response['statusCode']==200,response['body']
    return response['body'],yaml.safe_load(response['body'])

def test_export_delete_import_regenerate(system):
    system,p=create_generated(system);ident=p['api_id'];ai=system[3]
    content,root=export(system,ident)
    assert 'PRIVATE_SAMPLE_VALUE' not in content and p['ingest_key'] not in content
    op=root['paths']['/users/{id}']['get']
    assert op['description']=='Описание метода номер 1.' and op['parameters'][0]['description']=='Идентификатор пользователя.'
    assert op['responses']['200']['description']=='Получен ответ.'
    assert op['responses']['200']['content']['application/json']['schema']['properties']['title']['description']=='Название пользователя.'
    assert op['parameters'][0]['required'] is True and op['parameters'][0]['schema']=={'type':'integer'}
    assert yaml.safe_load(call(system,'GET','/projects/'+ident+'/openapi')['body'])==SPEC
    assert root['x-folio']['methods'][0]['historical']['count']==1
    data(call(system,'DELETE','/api/projects/'+ident,{'confirm':p['name']}))
    assert not repo(system[1]).list('runs',ident) and not repo(system[1]).list('logs',ident)
    imported=data(call(system,'POST','/api/projects',{'yaml':content}),201);new=imported['api_id']
    assert imported['documentation_imported'] and imported['documentation_state']=='current' and imported['log_count']==0
    assert imported['ingest_key']!=p['ingest_key'] and ai.calls==1
    assert yaml.safe_load(call(system,'GET','/projects/'+new+'/openapi')['body'])==SPEC
    html=call(system,'GET','/projects/'+new+'/docs')['body'];md=call(system,'GET','/projects/'+new+'/docs.md')['body']
    for document in (html,md):
        assert 'Описание метода номер 1.' in document and 'Историческая статистика' in document and 'PRIVATE_SAMPLE_VALUE' not in document
    assert not repo(system[1]).list('logs',new) and not repo(system[1]).list('stats',new)
    _,again=export(system,new)
    assert again==root
    token=data(call(system,'POST','/api/projects/'+new+'/share',{'mode':'enable'}))['token']
    page=dispatch('GET','/share/'+new+'/'+token,deps=system)['body']
    assert 'Описание метода номер 1.' in page and 'Историческая статистика' not in page
    data(call(system,'POST','/api/projects/'+new+'/logs',log('new')))
    assert data(call(system,'GET','/api/projects/'+new))['documentation_state']=='stale'
    generate_project(system,new)
    assert ai.calls==2 and ai.inputs[-1]['contract_description']=='Original method'
    _,updated=export(system,new)
    assert updated['paths']['/users/{id}']['get']['description']=='Описание метода номер 2.'
    assert updated['x-folio']['methods'][0]['historical']['count']==1
    assert 'Описание метода номер 1.' not in json.dumps(updated,ensure_ascii=False)


def test_tampered_contract_and_bad_editorial_are_rejected(system):
    system,p=create_generated(system);_,root=export(system,p['api_id'])
    root['paths']['/users/{id}']['get']['parameters'][0]['required']=False
    assert call(system,'POST','/api/projects',{'spec':root})['statusCode']==400
    _,root=export(system,p['api_id']);root['x-folio']['methods'][0]['editorial']['parameters'][0]['name']='other'
    assert call(system,'POST','/api/projects',{'spec':root})['statusCode']==400
    _,root=export(system,p['api_id']);root['x-folio']['methods'][0]['historical']['count']=999999
    assert call(system,'POST','/api/projects',{'spec':root})['statusCode']==400


def test_latest_export_uses_published_version_not_active(system):
    system,p=create_generated(system);ident=p['api_id'];new=copy.deepcopy(SPEC);new['info']['version']='2.0'
    data(call(system,'POST','/api/projects/'+ident+'/spec',{'spec':new}))
    _,root=export(system,ident);assert root['info']['version']=='1.0'
    assert yaml.safe_load(call(system,'GET','/projects/'+ident+'/openapi')['body'])['info']['version']=='2.0'


def test_update_with_portable_keeps_live_log_and_restore_is_stale(system):
    system,p=create_generated(system);content,_=export(system,p['api_id'])
    other=data(call(system,'POST','/api/projects',{'spec':SPEC}),201);ident=other['api_id']
    data(call(system,'POST','/api/projects/'+ident+'/logs',log('only-new')))
    saved=data(call(system,'POST','/api/projects/'+ident+'/spec',{'yaml':content}))
    assert saved['documentation_imported']
    result=data(call(system,'GET','/api/projects/'+ident))
    assert result['documentation_state']=='stale' and result['log_count']==1
    assert len(repo(system[1]).list('logs',ident))==1
    runs=data(call(system,'GET','/api/projects/'+ident+'/runs'))['runs']
    assert runs[0]['kind']=='imported_documentation' and '_portable_key' not in runs[0]


def test_shared_schema_is_not_rewritten_and_editorial_is_preserved(system):
    shared=copy.deepcopy(SPEC)
    shared['components']={'schemas':{'User':{'type':'object','properties':{'title':{'type':'string'}}}}}
    shared['paths']['/users/{id}']['get']['responses']['200']['content']['application/json']['schema']={'$ref':'#/components/schemas/User'}
    ai=FakeAI();ai.inputs=[];system=(*system[:3],ai)
    p=data(call(system,'POST','/api/projects',{'spec':shared}),201);generate_project(system,p['api_id'])
    content,root=export(system,p['api_id'])
    assert root['components']==shared['components']
    assert root['x-folio']['methods'][0]['editorial']['response_fields'][0]['description']=='Название пользователя.'
    p=data(call(system,'POST','/api/projects',{'yaml':content}),201)
    assert 'Название пользователя.' in call(system,'GET','/projects/'+p['api_id']+'/docs')['body']

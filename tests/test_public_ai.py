# Проверяет использование сохранённых пояснений модели в публичной документации.
from test_platform import system, call, data, log
from api_autodoc.platform import generate_project, repo
from api_autodoc.service import dispatch
from api_autodoc.ai import description_input


def test_public_uses_saved_ai_without_logs(system):
    class AI:
        enabled=True
        model='test'
        folder='test'
        calls=0
        def describe_metered(self, ep):
            self.calls+=1
            payload=description_input(ep)
            targets=payload['editorial_targets']
            return {'description':'Получение сведений о пользователе.',
                    'source':'yandexgpt','input_tokens':100,'output_tokens':20,
                    'api_overview':'Общее описание от языковой модели.',
                    'enrichment':{
                        'responses':[{'ref':targets['responses'][0]['ref'],'description':'Пояснение успешного ответа.'}],
                        'example_explanations':[{'ref':t['ref'],'description':'PRIVATE_LOG_COMMENT'} for t in targets['example_explanations']],
                        'observations':[{'ref':t['ref'],'description':'PRIVATE_OBSERVATION'} for t in targets['observations']]}}
    ai=AI();system=(*system[:3],ai)
    spec={'openapi':'3.0.3','info':{'title':'Users','version':'1.0'},'paths':{'/users/me':{'get':{
        'summary':'Current user','responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'type':'object','properties':{'title':{'type':'string'}}}}}}}}}}}
    p=data(call(system,'POST','/api/projects',{'spec':spec,'capture_bodies':True,'body_fields':['title']}),201)
    aid=p['api_id'];base='/api/projects/'+aid
    data(call(system,'POST',base+'/logs',log(path='/users/me',response_body={'title':'PRIVATE_LOG_VALUE'})))
    generate_project(system,aid)
    token=data(call(system,'POST',base+'/share',{'mode':'enable'}))['token']
    path='/share/'+aid+'/'+token
    before=ai.calls
    response=dispatch('GET',path,deps=system)
    assert response['statusCode']==200
    body=response['body']
    for value in ('Общее описание от языковой модели.','Получение сведений о пользователе.','Пояснение успешного ответа.'):
        assert value in body
    for value in ('PRIVATE_LOG_VALUE','PRIVATE_LOG_COMMENT','PRIVATE_OBSERVATION','data-ep-tab="activity"',p['ingest_key']):
        assert value not in body
    assert ai.calls==before==1
    # Даже если сохранённое пояснение повторило реальное значение, не публикуем его.
    project=repo(system[1]).get('apis',aid)
    run=repo(system[1]).get('runs',aid,project['latest_run_id'])
    import json
    key=run['result_keys'][0]
    result=json.loads(system[2].get(key));result['description']='Возвращает PRIVATE_LOG_VALUE.'
    system[2].put(key,json.dumps(result))
    body=dispatch('GET',path,deps=system)['body']
    assert 'PRIVATE_LOG_VALUE' not in body
    assert ai.calls==before

# Формирует описание собственного API платформы.
"""Автономная генерация OpenAPI платформы и шаблонов конфигурации Gateway."""
from pathlib import Path
import sys
import yaml
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from api_autodoc.project_store import schema


def build():
    routes={
        '/':['get'],'/connect':['get'],'/login':['get'],'/auth/yandex/start':['get'],'/auth/yandex/callback':['get'],'/api/session':['get','post','delete'],
        '/help':['get'],'/help/integration':['get'],'/help/import':['get'],'/help/openapi':['get'],**{f'/help/{name}':['get'] for name in ('start','privacy','generation','activity','troubleshooting')},'/health':['get'],'/api/spec/validate':['post'],'/api/spec/fetch':['post'],'/api/projects':['get','post'],
        '/api/projects/{api_id}':['get','patch','delete'],
        '/api/projects/{api_id}/spec':['get','post'],
        '/api/projects/{api_id}/spec/versions':['get'],
        '/api/projects/{api_id}/spec/preview':['post'],
        '/api/projects/{api_id}/spec/restore-draft':['post'],
        '/api/projects/{api_id}/logs/preview':['post'],
        '/projects/{api_id}/specs/{spec_id}/openapi':['get'],
        '/api/projects/{api_id}/token':['post'],
        '/api/projects/{api_id}/share':['get','post'],
        '/share/{api_id}/{share_token}':['get'],
        '/api/projects/{api_id}/logs':['get','post','delete'],
        '/api/projects/{api_id}/logs/revision':['get'],
        '/api/projects/{api_id}/logs/batch':['post'],
        '/api/projects/{api_id}/logs/import':['post'],
        '/api/projects/{api_id}/stats':['get'],
        '/api/projects/{api_id}/document-preview':['get'],
        '/api/projects/{api_id}/generate':['post'],
        '/api/projects/{api_id}/generation/estimate':['post'],
        '/api/projects/{api_id}/runs':['get'],
        '/api/projects/{api_id}/runs/{run_id}':['get'],
        '/api/projects/{api_id}/runs/{run_id}/resume':['post'],
        '/api/projects/{api_id}/runs/{run_id}/restore':['post'],
        '/api/projects/{api_id}/runs/{run_id}/cancel':['post'],
        '/projects/{api_id}':['get'],
        '/projects/{api_id}/docs':['get'],
        '/projects/{api_id}/docs.md':['get'],
        '/projects/{api_id}/openapi':['get'],
        '/projects/{api_id}/runs/{run_id}/docs':['get'],
        '/projects/{api_id}/runs/{run_id}/docs.md':['get'],
        '/products':['get','post'],'/products/{id}':['get','delete'],
        '/stats':['get'],'/spec':['post'],'/generate':['post'],'/docs':['get'],'/docs.md':['get'],
    }
    for section in ('overview','spec','logs','import','runs','integration','settings'):
        routes['/projects/{api_id}/'+section]=['get']
    paths={}
    for path,methods in routes.items():
        group={}
        parameters=[{'name':name,'in':'path','required':True,'schema':{'type':'string'}}
                    for name in ('api_id','run_id','spec_id','id','share_token') if '{'+name+'}' in path]
        if parameters: group['parameters']=parameters
        for method in methods:
            protected=path.startswith('/api/') and path!='/api/session'
            op={'summary':method.upper()+' '+path,'operationId':method+'_'+path.strip('/').replace('/','_').replace('{','').replace('}','').replace('.','_'),
                'responses':{'200':{'description':'Успешный ответ'},'400':{'description':'Ошибка валидации'},'401':{'description':'Требуется вход'},'403':{'description':'Доступ запрещён'}}}
            if protected: op['security']=[{'AdminToken':[]},{'SessionCookie':[]}]
            if method=='post' and any(path.endswith(x) for x in ('/logs','/logs/batch','/logs/import')): op['security']=[{'AdminToken':[]},{'IngestKey':[]},{'SessionCookie':[]}]
            if method in ('post','patch','delete'):
                op['requestBody']={'content':{'application/json':{'schema':{'type':'object'}}}}
            group[method]=op
        paths[path]=group
    document={'openapi':'3.0.3','info':{'title':'Folio API','version':'5.2.0',
        'description':'Управление независимыми API.'},
        'paths':paths,'components':{'securitySchemes':{
            'AdminToken':{'type':'apiKey','in':'header','name':'X-Admin-Token'},
            'IngestKey':{'type':'apiKey','in':'header','name':'X-Ingest-Key'},
            'SessionCookie':{'type':'apiKey','in':'cookie','name':'autodoc_session'}}}}
    schemas={
      'ProjectInput':{'type':'object','description':'Передайте yaml (исходный текст) или spec (JSON OpenAPI). base_url используется как адрес исходного API при явно включённом прокси.',
        'properties':{'name':{'type':'string','maxLength':200},'author':{'type':'string','maxLength':200},
          'description':{'type':'string','maxLength':2000},'base_url':{'type':'string','format':'uri'},'source_url':{'type':'string','format':'uri','description':'Исходный адрес файла OpenAPI для разрешения относительных серверов; файл не скачивается.'},
          'yaml':{'type':'string'},'spec':{'type':'object'},'related_files':{'type':'object','additionalProperties':{'type':'string'},'description':'Связанные YAML/JSON по относительным путям или исходным HTTP(S) URL. Без сетевой загрузки.'},'root_path':{'type':'string','maxLength':2048},'strict_validation':{'type':'boolean','default':False},'expected_spec_id':{'type':'string','description':'При замене: идентификатор версии, с которой выполнено сравнение'},'capture_bodies':{'type':'boolean','description':'По умолчанию false'},
          'defer_key':{'type':'boolean','default':False,'description':'При создании проекта отложить выпуск ключа до подключения прокси или отправки записей.'},'body_fields':{'type':'array','description':'Empty: automatic OpenAPI filtering. Non-empty: manual allowlist.','items':{'type':'string'}},'proxy_enabled':{'type':'boolean'}}},
      'ConnectionKeyInput':{'type':'object','properties':{'initialize':{'type':'boolean','default':False,'description':'Создать ключ только при его отсутствии; иначе 409. Без флага заменяет существующий ключ.'}}},
      'Log':{'type':'object','required':['request_id','timestamp','method','path','status_code','duration_ms'],
        'properties':{'request_id':{'type':'string','maxLength':128},'timestamp':{'type':'string','format':'date-time'},
          'method':{'type':'string','enum':['GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS','TRACE']},
          'path':{'type':'string','maxLength':2048},'route':{'type':'string'},
          'status_code':{'type':'integer','minimum':100,'maximum':599},
          'duration_ms':{'type':'number','minimum':0,'maximum':3600000},
          'request_body':{'description':'JSON-тело запроса'},'response_body':{'description':'JSON-тело ответа'},
          'request_content_type':{'type':'string','description':'MIME-тип запроса, если известен'},'response_content_type':{'type':'string','description':'MIME-тип ответа, если известен'},
          'request_body_present':{'type':'boolean','description':'true при явно переданном JSON null'},'response_body_present':{'type':'boolean','description':'true при явно переданном JSON null'}}},
      'LogBatch':{'type':'object','required':['logs'],'properties':{'logs':{'type':'array','items':{'$ref':'#/components/schemas/Log'}}}},
      'LogImport':{'type':'object','required':['format','content'],'properties':{'format':{'type':'string','enum':['json','jsonl','csv']},'content':{'type':'string'}}},
      'SessionInput':{'type':'object','required':['token'],'properties':{'token':{'type':'string','description':'Административный токен; не хранится в браузере'}}},
      'DeleteInput':{'type':'object','required':['confirm'],'properties':{'confirm':{'type':'string','description':'Точное название API для необратимого удаления'}}},
      'GenerationInput':{'type':'object','properties':{'async':{'type':'boolean','description':'true: вернуть 202 и выполнять в фоне; в облаке и для больших API включается автоматически'},
        'max_tokens':{'type':'integer','minimum':1,'description':'Лимит учтённых токенов на задачу'},
        'max_rub':{'type':'string','description':'Необязательный предел оценки RUB; требует тарифов на сервере'},
        'acknowledge_uncertain':{'type':'boolean','description':'Подтверждение ручного повтора запроса с неизвестным результатом'}}},
      'Error':{'type':'object','properties':{'error':{'type':'string'}}}
    }
    document['components']['schemas']=schemas
    for path,group in paths.items():
        for method,operation in group.items():
            if method=='parameters':continue
            target=None
            if method=='post' and path=='/api/session':target='SessionInput'
            elif method=='post' and path.endswith('/token'):target='ConnectionKeyInput'
            elif method=='post' and (path.endswith('/generate') or path=='/generate' or path.endswith('/resume')):target='GenerationInput'
            elif method=='post' and path.endswith('/logs'):target='Log'
            elif method=='post' and path.endswith('/logs/batch'):target='LogBatch'
            elif method=='post' and (path.endswith('/logs/import') or path.endswith('/logs/preview')):target='LogImport'
            elif method=='delete' and path=='/api/projects/{api_id}':target='DeleteInput'
            elif method in ('post','patch') and (path=='/api/projects' or path.endswith('/spec') or path=='/api/projects/{api_id}' or path=='/api/spec/validate' or path.endswith('/spec/preview')):target='ProjectInput'
            if method=='post' and path in ('/api/spec/fetch','/api/projects/{api_id}/spec/restore-draft'):
                field='url' if path.endswith('/fetch') else 'spec_id'
                operation['requestBody']['content']['application/json']['schema']={'type':'object','required':[field],'properties':{field:{'type':'string'}}}
            if target:operation['requestBody']['content']['application/json']['schema']={'$ref':'#/components/schemas/'+target}
            if path.startswith('/auth/yandex/'):
                operation['responses']['303']={'description':'Перенаправление OAuth'}
            if method=='post' and path in ('/api/projects','/products'):
                operation['responses']['201']={'description':'Создано'}
            if method=='post' and (path.endswith('/generate') or path=='/generate'):
                operation['responses']['202']={'description':'Задача поставлена в очередь; опрашивайте /runs/{job_id}'}
            if method=='delete' and path=='/products/{id}':operation['responses']['204']={'description':'Удалено без тела ответа'}
    (ROOT/'api/platform.yaml').write_text(yaml.safe_dump(document,allow_unicode=True,sort_keys=False),encoding='utf-8')
    # Аутентификация выполняется функцией. Эти описательные схемы API-ключей
    # не являются настройками авторизатора Gateway.
    document['components'].pop('securitySchemes',None)
    for path,group in paths.items():
        for method,op in group.items():
            if method=='parameters': continue
            op.pop('security',None)
            is_generator=False  # Все HTTP-маршруты аутентифицируются в API; до обработчика доходят только подписанные внутренние сообщения.
            op['x-yc-apigateway-integration']={'type':'cloud_functions','function_id':'__GEN_FUNCTION_ID__' if is_generator else '__API_FUNCTION_ID__',
                'service_account_id':'__GATEWAY_SA_ID__','payload_format_version':'0.1'}
    for path in ('/proxy/{api_id}', '/proxy/{api_id}/{proxy_path+}'):
        params=[{'name':'api_id','in':'path','required':True,'schema':{'type':'string'}}]
        if 'proxy_path' in path:params.append({'name':'proxy_path','in':'path','required':True,'schema':{'type':'string'}})
        group={'parameters':params}
        for method in ('get','post','put','patch','delete','head','options'):
            op={'summary':'Проксирование запроса','operationId':method+'_proxy_'+('nested' if 'proxy_path' in path else 'root'),
                'responses':{'default':{'description':'Ответ исходного API'}},'x-yc-apigateway-integration':{'type':'cloud_functions','function_id':'__API_FUNCTION_ID__','service_account_id':'__GATEWAY_SA_ID__','payload_format_version':'0.1'}}
            group[method]=op
        paths[path]=group
    (ROOT/'infrastructure/gateway.template.yaml').write_text(yaml.safe_dump(document,allow_unicode=True,sort_keys=False),encoding='utf-8')
    (ROOT/'infrastructure/platform_schema.yql').write_text(schema(True),encoding='utf-8')


if __name__=='__main__': build()

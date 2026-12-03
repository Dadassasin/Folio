# Создаёт демонстрационные проекты и данные.
"""Явная настройка локальной демонстрации: товары, задачи и документация самой платформы.

Из Tasks/OpenAPI не создаётся реальный исходный API; его журналы импортируются как
учебные тестовые данные. Команда отказывается работать с облачными хранилищами.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))


def main():
    from api_autodoc.service import dependencies,dispatch
    from api_autodoc.cli import bootstrap
    from api_autodoc.platform import repo,create_project,ingest,update_spec,load_spec
    deps=dependencies()
    if deps[0].db_backend!='sqlite' or deps[0].storage_backend!='local':
        raise SystemExit('Demo fixtures are local-only. Cloud operations require separate permission.')
    bootstrap()
    for method,path,body in [('GET','/products',None),('GET','/products/12',None),('GET','/products/missing',None),
                             ('POST','/products',{'name':'Notebook','price':250})]:
        dispatch(method,path,body,deps=deps)
    repository=repo(deps[1])
    for api_id,file in [('tasks-demo','tasks.yaml'),('autodoc-platform','platform.yaml')]:
        if not repository.get('apis',api_id):
            create_project(deps,{'yaml':(ROOT/'api'/file).read_text(encoding='utf-8'),
                                'author':'Локальная демонстрация','capture_bodies':True},api_id)
        elif repository.get('apis',api_id).get('status')=='active':
            project=repository.get('apis',api_id)
            metadata,_=load_spec(deps,project)
            raw=(ROOT/'api'/file).read_bytes()
            if deps[2].get(metadata['object_key'])!=raw:
                update_spec(deps,api_id,{'yaml':raw.decode(),'author':'Локальная демонстрация'})
    now=datetime.now(timezone.utc).isoformat()
    result=ingest(deps,'tasks-demo',[
        {'request_id':'fixture-tasks-get','timestamp':now,'method':'GET','path':'/tasks/42','status_code':200,'duration_ms':12.5,
         'response_body':{'id':'42','title':'Review specification','completed':False}},
        {'request_id':'fixture-tasks-post','timestamp':now,'method':'POST','path':'/tasks','status_code':201,'duration_ms':18.2,
         'request_body':{'title':'Publish documentation'},'response_body':{'id':'43','title':'Publish documentation','completed':False}}]) if repository.get('apis','tasks-demo').get('status')=='active' else {'skipped':'Проект удалён или недоступен'}
    print('Tasks: explicitly imported educational fixture logs:',json.dumps(result))
    print('Проекты и записи готовы. Создайте документацию с YandexGPT в интерфейсе Folio.')


if __name__=='__main__': main()

# Подготавливает демонстрационные данные для просмотра интерфейса.
"""Необязательные локальные данные предпросмотра дизайна, не реальная история трафика."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api_autodoc.service import dependencies
from api_autodoc.platform import ingest, generate_project
from api_autodoc.ai import AIDescriber

def main():
    deps=dependencies()
    if deps[0].db_backend!='sqlite' or deps[0].storage_backend!='local':
        raise SystemExit('Design preview requires local storage only.')
    now=datetime.now(timezone.utc)
    logs=[]
    for day,count in enumerate([8,12,9,16,13,18,14]):
        for i in range(count):
            ts=now-timedelta(days=6-day,minutes=count-i)
            method,path,status=('POST','/tasks',201) if i%5==0 else ('GET','/tasks/42',404 if i%11==0 else 200)
            logs.append({'request_id':f'design-preview-{day}-{i}','timestamp':ts.isoformat(),'method':method,'path':path,'status_code':status,'duration_ms':18+i%12,'request_body':{'title':'Review API contract'} if method=='POST' else None,'response_body':{'id':'42','title':'Review API contract','completed':False} if status<400 else {'error':'Not found'}})
    print('Imported local educational fixture:',ingest(deps,'tasks-demo',logs))
    run=generate_project((*deps[:3],AIDescriber()),'tasks-demo')
    print('Local document regenerated:',run['run_id'])
if __name__=='__main__': main()

"""Collect actual HTTP responses, without Folio proxy, for subsequent JSON import."""
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from uuid import uuid4
BASE='https://jsonplaceholder.typicode.com'
CASES=[('GET','/posts/1',None),('GET','/posts/2',None),('GET','/posts/101',None),('POST','/posts',{'userId':1,'title':'Folio import demo','body':'Test publication'}),('PATCH','/posts/1',{'title':'Updated title'}),('GET','/posts/3',None)]
rows=[]
for method,path,body in CASES:
    start=perf_counter(); stamp=datetime.now(timezone.utc).isoformat()
    req=Request(BASE+path, data=json.dumps(body).encode() if body is not None else None, headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'Folio-classroom-demo/1.0'},method=method)
    try:
        try:
            with urlopen(req,timeout=15) as response: status=response.status; raw=response.read(16001)
        except HTTPError as exc:
            status=exc.code; raw=exc.read(16001)
    except (URLError,TimeoutError,OSError) as exc:
        print(method,path,'network error:',exc); continue
    duration=round((perf_counter()-start)*1000,2)
    try: result=json.loads(raw) if len(raw)<=16000 else None
    except (ValueError,UnicodeError): result=None
    if not isinstance(result,(dict,list)): result=None
    rows.append({'request_id':uuid4().hex,'timestamp':stamp,'method':method,'path':path,'status_code':status,'duration_ms':duration,'request_body':body,'response_body':result})
    print(method,path,status,duration,'ms')
if not rows: raise SystemExit('No HTTP responses received; no import file created.')
out=Path(__file__).with_name('logs-real.json');out.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8');print('Saved:',out)

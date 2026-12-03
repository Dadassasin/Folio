# Демонстрационное HTTP-приложение с API задач.
"""Небольшой действующий API задач с асинхронной отправкой в AutoDoc, ограничениями и устойчивостью к сбоям.

Запуск: python examples/tasks_app.py --api-id tasks-demo --port 8101
Укажите AUTODOC_URL и AUTODOC_INGEST_KEY в окружении. Тела запросов не отправляются.
"""
import argparse
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
import queue
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request,urlopen
import uuid


def create_server(port,api_id,autodoc_url='',key=''):
    tasks={};lock=threading.Lock();events=queue.Queue(maxsize=100)
    def worker():
        while True:
            event=events.get()
            try:
                if event is None: return
                if autodoc_url and key:
                    req=Request(autodoc_url.rstrip('/')+f'/api/projects/{api_id}/logs',
                                data=json.dumps(event).encode(),headers={'Content-Type':'application/json','X-Ingest-Key':key},method='POST')
                    with urlopen(req,timeout=1) as response: response.read()
            except Exception:
                pass  # Телеметрия не должна изменять ответ API задач.
            finally: events.task_done()
    thread=threading.Thread(target=worker,daemon=True);thread.start()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self): self.handle_request('GET')
        def do_POST(self): self.handle_request('POST')
        def do_PATCH(self): self.handle_request('PATCH')
        def do_DELETE(self): self.handle_request('DELETE')
        def handle_request(self,method):
            started=time.perf_counter();path=urlsplit(self.path).path;status=404;answer={'error':'Not found'}
            try:
                size=int(self.headers.get('Content-Length',0))
                if not 0<=size<=16000: raise ValueError()
                body=json.loads(self.rfile.read(size)) if size else {}
                ident=path.split('/')[-1]
                with lock:
                    if path=='/tasks' and method=='GET': status=200;answer=list(tasks.values())
                    elif path=='/tasks' and method=='POST':
                        if not isinstance(body,dict) or not isinstance(body.get('title'),str) or not 1<=len(body['title'])<=200: raise ValueError()
                        if 'completed' in body and type(body['completed'])!=bool:raise ValueError()
                        ident=uuid.uuid4().hex[:12];answer={'id':ident,'title':body['title'],'completed':body.get('completed',False)};tasks[ident]=answer;status=201
                    elif path.startswith('/tasks/') and ident in tasks:
                        if method=='GET':status=200;answer=tasks[ident]
                        elif method=='DELETE':del tasks[ident];status=204;answer=None
                        elif method=='PATCH':
                            if not isinstance(body,dict): raise ValueError()
                            if 'title' in body and (not isinstance(body['title'],str) or not 1<=len(body['title'])<=200): raise ValueError()
                            if 'completed' in body and type(body['completed'])!=bool: raise ValueError()
                            tasks[ident].update({k:v for k,v in body.items() if k in ('title','completed')});status=200;answer=tasks[ident]
            except (ValueError,TypeError):status=400;answer={'error':'Invalid task data'}
            payload=b'' if status==204 else json.dumps(answer).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            event={'request_id':uuid.uuid4().hex,'timestamp':datetime.now(timezone.utc).isoformat(),'method':method,'path':path,
                   'status_code':status,'duration_ms':round((time.perf_counter()-started)*1000,3)}
            try:events.put_nowait(event)
            except queue.Full:pass
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.telemetry_queue=events
    return server


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--port',type=int,default=8101);parser.add_argument('--api-id',default='tasks-demo');args=parser.parse_args()
    server=create_server(args.port,args.api_id,os.getenv('AUTODOC_URL',''),os.getenv('AUTODOC_INGEST_KEY',''))
    print(f'Tasks API: http://127.0.0.1:{server.server_port}/tasks')
    server.serve_forever()

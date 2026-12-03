# Автоматизированные проверки интеграции с реальным локальным API задач.
"""Интеграция двух реальных серверов: HTTP API задач → HTTP AutoDoc → изолированный проект."""
import importlib.util
import json
import threading
import time
from urllib.request import Request,urlopen
from http.server import ThreadingHTTPServer
from api_autodoc.config import ROOT,Config
from api_autodoc.stores import SQLiteStore
from api_autodoc.artifacts import LocalArtifacts
from api_autodoc.ai import AIDescriber
from api_autodoc.service import dispatch
from api_autodoc.platform import create_project,repo,generate_project


def test_real_tasks_api_delivery_and_fail_open(monkeypatch,tmp_path):
    import api_autodoc.local_server as local
    spec=importlib.util.spec_from_file_location('tasks_app',ROOT/'examples/tasks_app.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,admin_token='test-secret'),SQLiteStore(tmp_path/'app.db'),LocalArtifacts(tmp_path/'files'),AIDescriber())
    project=create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')})
    other=create_project(deps,{'yaml':(ROOT/'api/products.yaml').read_text(encoding='utf-8')})
    monkeypatch.setattr(local,'dispatch',lambda *a,**kw:dispatch(*a,**kw,deps=deps))
    collector=ThreadingHTTPServer(('127.0.0.1',0),local.Handler)
    tasks=module.create_server(0,project['api_id'],f'http://127.0.0.1:{collector.server_port}',project['ingest_key'])
    threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in (collector,tasks)]
    for thread in threads:thread.start()
    base=f'http://127.0.0.1:{tasks.server_port}'
    try:
        request=Request(base+'/tasks',data=json.dumps({'title':'Real HTTP task'}).encode(),headers={'Content-Type':'application/json'},method='POST')
        with urlopen(request) as response:
            assert response.status==201
            ident=json.loads(response.read())['id']
        with urlopen(base+'/tasks/'+ident) as response: assert response.status==200
        with urlopen(Request(base+'/tasks/'+ident,data=json.dumps({'completed':True}).encode(),method='PATCH',headers={'Content-Type':'application/json'})) as response:
            assert response.status==200 and json.loads(response.read())['completed'] is True
        with urlopen(Request(base+'/tasks/'+ident,method='DELETE')) as response: assert response.status==204
        deadline=time.monotonic()+5
        while repo(deps[1]).get('apis',project['api_id'])['log_count']<4 and time.monotonic()<deadline:
            time.sleep(.02)
        assert repo(deps[1]).get('apis',project['api_id'])['log_count']==4
        assert repo(deps[1]).get('apis',other['api_id'])['log_count']==0
        result=generate_project(deps,project['api_id'])
        assert result['requests']==4
        # Сборщик остановлен; исходный API задач должен по-прежнему возвращать собственный ответ.
        collector.shutdown();collector.server_close()
        with urlopen(base+'/tasks',timeout=2) as response: assert response.status==200
    finally:
        tasks.shutdown();tasks.server_close()
        if threads[0].is_alive():collector.shutdown();collector.server_close()
        for thread in threads:thread.join(timeout=2)
        tasks.telemetry_queue.put(None)


def test_delete_confirmation_body_over_http(monkeypatch,tmp_path):
    import api_autodoc.local_server as local
    deps=(Config(yandex_id_enabled=False,access_code_enabled=True,allow_offline_generation=True,admin_token='test-secret'),SQLiteStore(tmp_path/'app.db'),LocalArtifacts(tmp_path/'files'),AIDescriber())
    project=create_project(deps,{'yaml':(ROOT/'api/tasks.yaml').read_text(encoding='utf-8')})
    monkeypatch.setattr(local,'dispatch',lambda *a,**kw:dispatch(*a,**kw,deps=deps))
    server=ThreadingHTTPServer(('127.0.0.1',0),local.Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        request=Request(f'http://127.0.0.1:{server.server_port}/api/projects/{project["api_id"]}',
                        data=json.dumps({'confirm':project['name']}).encode(),method='DELETE',headers={'X-Admin-Token':'test-secret','Content-Type':'application/json'})
        with urlopen(request) as response: assert json.loads(response.read())['status']=='deleted'
    finally:server.shutdown();server.server_close();thread.join(timeout=2)

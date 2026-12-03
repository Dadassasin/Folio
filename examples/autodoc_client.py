# Пример клиента, который отправляет сведения о запросах в Folio.
"""Отправитель только метаданных с ограничениями и устойчивостью к сбоям, а также универсальное промежуточное ПО ASGI."""
from datetime import datetime,timezone
import json
import queue
import re
import threading
import time
from urllib.request import Request,urlopen
import uuid


class AutoDocClient:
    def __init__(self,base_url,api_id,key):
        if not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}',api_id): raise ValueError('Invalid api_id')
        self.url=base_url.rstrip('/')+f'/api/projects/{api_id}/logs'
        self.key=key
        self.queue=queue.Queue(maxsize=100)
        threading.Thread(target=self._worker,daemon=True).start()

    def emit(self,method,path,status,duration_ms):
        event={'request_id':uuid.uuid4().hex,'timestamp':datetime.now(timezone.utc).isoformat(),
               'method':method,'path':path.split('?',1)[0],'status_code':status,'duration_ms':duration_ms}
        try:self.queue.put_nowait(event)
        except queue.Full:pass

    def _worker(self):
        while True:
            event=self.queue.get()
            try:
                request=Request(self.url,data=json.dumps(event).encode(),method='POST',
                                headers={'Content-Type':'application/json','X-Ingest-Key':self.key})
                with urlopen(request,timeout=1) as response: response.read()
            except Exception:
                pass  # Добавьте локальный счётчик потерянных событий, если требуются гарантии доставки.
            finally:self.queue.task_done()


class AutoDocASGIMiddleware:
    """Оборачивает приложение ASGI (включая FastAPI), не изменяя тела запросов и ответов."""
    def __init__(self,app,client): self.app,self.client=app,client
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        started=time.perf_counter();status=500
        async def wrapped(message):
            nonlocal status
            if message['type']=='http.response.start':status=message['status']
            await send(message)
        try:return await self.app(scope,receive,wrapped)
        finally:
            try:self.client.emit(scope['method'],scope['path'],status,(time.perf_counter()-started)*1000)
            except Exception:pass

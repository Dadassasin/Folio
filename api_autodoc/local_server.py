# Запускает локальный HTTP-сервер с общей серверной логикой Folio.
"""Локальный HTTP-сервер с той же логикой, что в Yandex Cloud Functions."""
import json
import base64
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from .service import dispatch

class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        # URL могут содержать учётные данные даже вне OAuth (параметры запроса и путь).
        self.log_message('"%s" %s %s',self.command,str(code),str(size))

    def log_error(self, format, *args):
        # BaseHTTPRequestHandler может включать некорректные исходные строки запроса.
        self.log_message('HTTP request rejected')

    def do_HEAD(self): self._handle('HEAD')
    def do_GET(self): self._handle('GET')
    def do_POST(self): self._handle('POST')
    def do_DELETE(self): self._handle('DELETE')
    def do_PUT(self): self._handle('PUT')
    def do_PATCH(self): self._handle('PATCH')
    def do_OPTIONS(self): self._handle('OPTIONS')

    def _handle(self,method):
        parsed=urlsplit(self.path)
        path=parsed.path
        raw=b''
        if path.startswith('/proxy/') and self.headers.get('Transfer-Encoding'):
            self.send_error(400,'Chunked request bodies are not supported')
            return
        if method in ('POST', 'PUT', 'PATCH', 'DELETE') or path.startswith('/proxy/'):
            try:
                size=int(self.headers.get('Content-Length','0'))
            except ValueError:
                self.send_error(400,'Invalid Content-Length')
                return
            if size>2_500_000 or size<0:
                self.send_error(413,'Request body too large')
                return
            raw=self.rfile.read(size)
        try:
            body=json.loads(raw) if raw and not path.startswith('/proxy/') else None
        except (ValueError,UnicodeDecodeError):
            body=None
        try:
            result=dispatch(method,path,body,dict(self.headers),raw_body=raw,query=parsed.query)
        except Exception as exc:
            import logging
            logging.error('Local request failed (%s)', type(exc).__name__)
            from .http_response import respond
            result=respond(500,{'error':'Внутренняя ошибка сервиса'})
        content=base64.b64decode(result['body']) if result.get('isBase64Encoded') else result['body'].encode('utf-8')
        self.send_response(result['statusCode'])
        for k,v in result.get('headers',{}).items():
            self.send_header(k,v)
        for k,values in result.get('multiValueHeaders',{}).items():
            for v in values:self.send_header(k,v)
        self.send_header('Content-Length',str(len(content)))
        self.end_headers()
        if method!='HEAD':self.wfile.write(content)


def main():
    from .service import dependencies
    from .job_dispatch import start_local_recovery
    server=ThreadingHTTPServer(('127.0.0.1',8000),Handler)
    print('Локальный API: http://127.0.0.1:8000  |  документация: /docs')
    stop=start_local_recovery(dependencies())
    try:server.serve_forever()
    finally:stop.set();server.server_close()

if __name__=='__main__':
    main()

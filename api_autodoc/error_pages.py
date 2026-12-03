# Формирует страницы ошибок и согласованные ответы для API.
"""Публичные ответы об ошибках без зависимостей. Клиенты API и прокси получают JSON."""
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, select_autoescape
from .http_response import respond

ERRORS={403:('Доступ ограничен','У вас нет доступа к этой странице.'),404:('Маршрут не найден','Запрашиваемая страница не существует или была перемещена.'),500:('Что-то пошло не так','Не удалось обработать запрос. Попробуйте ещё раз.'),502:('Сервис временно недоступен','Не удалось получить ответ от сервиса. Попробуйте ещё раз.'),504:('Время ожидания истекло','Сервис не ответил вовремя. Попробуйте ещё раз.'),503:('Сервис временно недоступен','Некоторые функции Folio временно недоступны. Подключение будет проверено автоматически.')}

def browser_page(method,path,headers):
    headers={str(k).lower():str(v) for k,v in (headers or {}).items()}
    return 'application/json' not in headers.get('accept','') and method.upper() in ('GET','HEAD') and path not in ('/health','/ready','/api','/proxy') and not path.startswith(('/api/','/proxy/','/products')) and not path.endswith(('.md','.yaml','.json')) and ('text/html' in headers.get('accept','') or path in ('/','/login','/connect','/help') or path.startswith(('/help/','/projects/','/share/')))

def error_page(status, *, retry_database=False):
    title,description=ERRORS[status]
    if status==503 and not retry_database:description='Некоторые функции Folio временно недоступны. Повторите попытку позже.'
    env=Environment(loader=FileSystemLoader(str(Path(__file__).resolve().parent.parent/'templates')),autoescape=select_autoescape(['html']))
    return {'statusCode':status,'headers':{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",'X-Frame-Options':'DENY','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',**({'Retry-After':'10'} if status==503 else {})},'isBase64Encoded':False,'body':env.get_template('error-page.html').render(status=status,title=title,description=description,retry_database=retry_database)}

def unavailable(method,path,headers):
    if browser_page(method,path,headers):return error_page(503,retry_database=not path.startswith('/auth/'))
    return respond(503,{'error':'База данных временно недоступна. Повторите позже.','code':'database_unavailable'},{'Retry-After':'10'})

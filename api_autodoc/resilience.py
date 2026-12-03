# Обрабатывает временную недоступность зависимостей сервиса.
"""Ограниченный автоматический выключатель зависимостей на экземпляр; без повторов неоднозначных записей."""
import logging
import threading
import time

class DatabaseUnavailable(RuntimeError):
    pass

_TRANSIENT = {'Unavailable','Overloaded','Timeout','DeadlineExceeded','ConnectionError',
              'ConnectionFailure','TransportError','BadSession','SessionExpired','SessionBusy',
              'SessionPoolEmpty','SessionPoolClosed','DiscoveryFailed','TimeoutError',
              'ClientInternalError','Undetermined','ServiceUnavailable','ConnectionLost'}

def temporary_database_error(exc):
    if isinstance(exc, DatabaseUnavailable): return True
    if type(exc).__name__ in _TRANSIENT: return True
    # Статус gRPC, а не произвольный текст исключений или пользовательский ввод.
    code=getattr(exc,'code',None)
    if callable(code):
        try: return getattr(code(),'name','') in {'UNAVAILABLE','DEADLINE_EXCEEDED','RESOURCE_EXHAUSTED'}
        except Exception: return False
    return False

class Circuit:
    def __init__(self, *, clock=time.monotonic, delay=8, max_delay=60):
        self.clock=clock; self.delay=delay; self.max_delay=max_delay
        self.lock=threading.Lock(); self.until=0.; self.failures=0; self.probing=False
    def run(self, operation):
        with self.lock:
            if self.until>self.clock() or self.probing: raise DatabaseUnavailable('Database temporarily unavailable')
            probe=bool(self.failures)
            if probe:self.probing=True
            epoch=self.failures
        try:
            result=operation()
        except Exception as exc:
            with self.lock:
                if probe:self.probing=False
                if temporary_database_error(exc):
                    self.failures+=1
                    self.until=self.clock()+min(self.max_delay,self.delay*2**min(self.failures-1,5))
                    logging.warning('YDB temporarily unavailable (%s)',type(exc).__name__)
                elif probe:
                    # Ошибка, не связанная с соединением, означает восстановление связи.
                    self.failures=0;self.until=0.
            if temporary_database_error(exc):raise DatabaseUnavailable('Database temporarily unavailable') from None
            raise
        with self.lock:
            if probe:self.probing=False
            if self.failures==epoch:self.failures=0;self.until=0.
        return result

class StorageUnavailable(RuntimeError):
    """Сбой операции с артефактом, не обязательно сбой YDB или API."""

def temporary_storage_error(exc):
    if isinstance(exc,StorageUnavailable):return True
    if type(exc).__name__ in {'EndpointConnectionError','ConnectTimeoutError','ReadTimeoutError','ConnectionClosedError','HTTPClientError','SSLError','NoCredentialsError','PartialCredentialsError','CredentialRetrievalError'}:return True
    response=getattr(exc,'response',{}) or {}
    if not isinstance(response,dict):return False
    return response.get('ResponseMetadata',{}).get('HTTPStatusCode') in (401,403,429,500,502,503,504) or response.get('Error',{}).get('Code') in {'SlowDown','ServiceUnavailable','InternalError','RequestTimeout','ExpiredToken','AccessDenied','InvalidAccessKeyId','SignatureDoesNotMatch','NoSuchBucket'}

def storage_operation(fn):
    from functools import wraps
    @wraps(fn)
    def wrapped(*args,**kwargs):
        try:return fn(*args,**kwargs)
        except Exception as exc:
            if temporary_storage_error(exc):
                logging.warning('Object Storage unavailable (%s)',type(exc).__name__)
                raise StorageUnavailable('Object Storage unavailable') from None
            raise
    return wrapped

# Реализует хранение структурированных данных в SQLite и YDB.
"""Единый интерфейс хранения для локального SQLite и облачного YDB."""
import json
import sqlite3
from pathlib import Path
from contextlib import contextmanager

SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS products (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, price REAL NOT NULL);
CREATE TABLE IF NOT EXISTS request_logs (
    request_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, method TEXT NOT NULL,
    route TEXT NOT NULL, status_code INTEGER NOT NULL, duration_ms INTEGER NOT NULL,
    request_json TEXT NOT NULL, response_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_specs (
    spec_id TEXT PRIMARY KEY, version TEXT NOT NULL, author TEXT NOT NULL,
    created_at TEXT NOT NULL, object_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documentation_runs (
    run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, version TEXT NOT NULL,
    object_key TEXT NOT NULL, status TEXT NOT NULL, ai_mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS endpoint_stats (
    endpoint_key TEXT PRIMARY KEY, method TEXT NOT NULL, route TEXT NOT NULL,
    calls INTEGER NOT NULL, errors INTEGER NOT NULL,
    avg_duration_ms REAL NOT NULL, has_example INTEGER NOT NULL,
    last_updated TEXT NOT NULL);
"""


class SQLiteStore:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(SQLITE_DDL)

    @contextmanager
    def _connect(self):
        con=sqlite3.connect(self.path)
        try:
            with con:
                yield con
        finally:
            con.close()

    def _write(self, sql, params):
        with self._connect() as con:
            con.execute(sql, params)

    def _read(self, sql, params=()):
        with self._connect() as con:
            con.row_factory = sqlite3.Row
            return [dict(r) for r in con.execute(sql, params).fetchall()]

    def seed(self):
        for item in [{'id':'12','name':'Keyboard','price':2500.0},
                     {'id':'25','name':'Mouse','price':1500.0}]:
            self._write('INSERT OR IGNORE INTO products VALUES (?, ?, ?)',
                        (item['id'],item['name'],item['price']))

    def list_products(self):
        return self._read('SELECT id,name,price FROM products ORDER BY id LIMIT 100')

    def get_product(self, product_id):
        rows = self._read('SELECT id,name,price FROM products WHERE id=?', (product_id,))
        return rows[0] if rows else None

    def add_product(self, item):
        self._write('INSERT INTO products VALUES (?,?,?)', (item['id'],item['name'],item['price']))

    def delete_product(self, product_id):
        exists = self.get_product(product_id) is not None
        if exists:
            self._write('DELETE FROM products WHERE id=?', (product_id,))
        return exists

    def add_log(self, row):
        self._write('INSERT INTO request_logs VALUES (?,?,?,?,?,?,?,?)',
                    tuple(row[k] for k in ('request_id','created_at','method','route',
                        'status_code','duration_ms','request_json','response_json')))

    def list_logs(self, limit=3000):
        return self._read('SELECT * FROM request_logs ORDER BY created_at DESC LIMIT ?', (limit,))

    def add_spec(self, row):
        self._write('INSERT OR REPLACE INTO api_specs VALUES (?,?,?,?,?)',
                    tuple(row[k] for k in ('spec_id','version','author','created_at','object_key')))

    def add_run(self, row):
        self._write('INSERT OR REPLACE INTO documentation_runs VALUES (?,?,?,?,?,?)',
                    tuple(row[k] for k in ('run_id','created_at','version','object_key','status','ai_mode')))

    def add_stats(self, stats, timestamp):
        # Старые методы не должны оставаться на дашборде после замены OpenAPI.
        with self._connect() as con:
            con.execute('DELETE FROM endpoint_stats')
            con.executemany('INSERT INTO endpoint_stats VALUES (?,?,?,?,?,?,?,?)',
                            [(x['key'],x['method'],x['path'],x['count'],x['errors'],
                              x['avg_ms'],int(x['has_example']),timestamp) for x in stats])

    def list_stats(self):
        return self._read('SELECT * FROM endpoint_stats ORDER BY route,method')


class YDBStore:
    """YDB Query Service с параметризованными запросами. Таблицы создаются через init_schema."""
    def __init__(self, endpoint, database, auth='env'):
        import threading
        from .resilience import Circuit
        self.endpoint,self.database,self.auth=endpoint,database,auth
        self.circuit=Circuit(); self._pool=None; self._driver=None; self._connect_lock=threading.Lock()

    @property
    def pool(self):
        # Не открываем соединение gRPC при создании оболочки приложения.
        if self._pool is not None:return self._pool
        with self._connect_lock:
            if self._pool is not None:return self._pool
            import ydb
            if self._driver is None:
                if self.auth=='metadata':
                    import ydb.iam
                    credentials=ydb.iam.MetadataUrlCredentials()
                else:credentials=ydb.credentials_from_env_variables()
                self._driver=ydb.Driver(endpoint=self.endpoint,database=self.database,credentials=credentials)
            self._driver.wait(fail_fast=True,timeout=3)
            self._pool=ydb.QuerySessionPool(self._driver)
            return self._pool

    @property
    def driver(self):
        self.pool
        return self._driver

    @property
    def ydb(self):
        import ydb
        return ydb

    def retry_operation(self, operation, *, read_only=False):
        # SDK повторяет только заведомо безопасные транзакции; неоднозначные фиксации не
        # объявляются идемпотентными. Автоматический выключатель предотвращает повторные сбои экземпляра.
        return self.circuit.run(lambda:self.pool.retry_operation_sync(operation,
            retry_settings=self.ydb.RetrySettings(max_retries=2,idempotent=read_only)))

    def _run(self, sql, params=None):
        def execute():
            rs=self.pool.execute_with_retries(sql,params or {},retry_settings=self.ydb.RetrySettings(max_retries=2))
            return [dict(row.items()) for row in rs[0].rows] if rs else []
        return self.circuit.run(execute)

    def init_schema(self, schema_file):
        """Запускается однократно из CLI, не из Cloud Functions."""
        ddl = Path(schema_file).read_text(encoding='utf-8')
        for statement in ddl.split(';'):
            if statement.strip():
                self._run(statement.strip() + ';')

    def seed(self):
        for item in [{'id':'12','name':'Keyboard','price':2500.0},
                     {'id':'25','name':'Mouse','price':1500.0}]:
            if self.get_product(item['id']) is None:
                self.add_product(item)

    def list_products(self):
        return self._run('SELECT id, name, price FROM products ORDER BY id LIMIT 100;')

    def get_product(self, product_id):
        rows = self._run('DECLARE $id AS Utf8; SELECT id,name,price FROM products WHERE id=$id;',
                         {'$id': product_id})
        return rows[0] if rows else None

    def add_product(self, item):
        self._run('''DECLARE $id AS Utf8; DECLARE $name AS Utf8; DECLARE $price AS Double;
        UPSERT INTO products (id,name,price) VALUES ($id,$name,$price);''',
        {'$id':item['id'],'$name':item['name'],'$price':float(item['price'])})

    def delete_product(self, product_id):
        if self.get_product(product_id) is None:
            return False
        self._run('DECLARE $id AS Utf8; DELETE FROM products WHERE id=$id;', {'$id':product_id})
        return True

    def add_log(self, row):
        sql = '''DECLARE $rid AS Utf8; DECLARE $created AS Utf8;
        DECLARE $method AS Utf8; DECLARE $route AS Utf8;
        DECLARE $status AS Int64; DECLARE $duration AS Int64;
        DECLARE $req AS Utf8; DECLARE $resp AS Utf8;
        UPSERT INTO request_logs (request_id,created_at,method,route,status_code,duration_ms,request_json,response_json)
        VALUES ($rid,$created,$method,$route,$status,$duration,$req,$resp);'''
        self._run(sql, {'$rid':row['request_id'],'$created':row['created_at'],
                        '$method':row['method'],'$route':row['route'],
                        '$status':row['status_code'],'$duration':row['duration_ms'],
                        '$req':row['request_json'],'$resp':row['response_json']})

    def list_logs(self, limit=3000):
        limit = max(1,min(int(limit),3000))
        return self._run(f'SELECT * FROM request_logs ORDER BY created_at DESC LIMIT {limit};')

    def add_spec(self,row):
        self._run('''DECLARE $id AS Utf8; DECLARE $v AS Utf8; DECLARE $a AS Utf8;
        DECLARE $date AS Utf8; DECLARE $key AS Utf8;
        UPSERT INTO api_specs (spec_id,version,author,created_at,object_key)
        VALUES ($id,$v,$a,$date,$key);''',
        {'$id':row['spec_id'],'$v':row['version'],'$a':row['author'],
         '$date':row['created_at'],'$key':row['object_key']})

    def add_run(self,row):
        self._run('''DECLARE $id AS Utf8; DECLARE $date AS Utf8; DECLARE $v AS Utf8;
        DECLARE $key AS Utf8; DECLARE $status AS Utf8; DECLARE $ai AS Utf8;
        UPSERT INTO documentation_runs (run_id,created_at,version,object_key,status,ai_mode)
        VALUES ($id,$date,$v,$key,$status,$ai);''',
        {'$id':row['run_id'],'$date':row['created_at'],'$v':row['version'],
         '$key':row['object_key'],'$status':row['status'],'$ai':row['ai_mode']})

    def add_stats(self,stats,timestamp):
        # Предыдущая версия API может содержать другие маршруты.
        sql = '''DECLARE $key AS Utf8; DECLARE $method AS Utf8; DECLARE $route AS Utf8;
        DECLARE $calls AS Int64; DECLARE $errors AS Int64; DECLARE $avg AS Double;
        DECLARE $example AS Int64; DECLARE $updated AS Utf8;
        UPSERT INTO endpoint_stats (endpoint_key,method,route,calls,errors,avg_duration_ms,has_example,last_updated)
        VALUES ($key,$method,$route,$calls,$errors,$avg,$example,$updated);'''
        def replace(session):
            with session.transaction() as tx:
                with tx.execute('DELETE FROM endpoint_stats;'):
                    pass
                for x in stats:
                    with tx.execute(sql, {'$key':x['key'],'$method':x['method'],'$route':x['path'],
                                         '$calls':x['count'],'$errors':x['errors'],
                                         '$avg':float(x['avg_ms']),'$example':int(x['has_example']),
                                         '$updated':timestamp}):
                        pass
                tx.commit()
        self.retry_operation(replace)

    def list_stats(self):
        return self._run('SELECT * FROM endpoint_stats ORDER BY route,method;')

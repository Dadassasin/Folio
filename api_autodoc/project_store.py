# Организует операции хранения проектов и связанных записей.
"""Дополняющее хранение нескольких API; старые таблицы остаются неизменными.

Оба хранилища изменяют данные в сериализуемых транзакциях. Облачный DDL выполняется только
явной командой миграции или инициализации, а не при запуске функции.
"""
import json
from .stores import SQLiteStore

TABLES = {
    'auth': {'api_id':'Utf8','id':'Utf8','payload':'Utf8'},
    'apis': {'api_id':'Utf8','payload':'Utf8'},
    'specs': {'api_id':'Utf8','id':'Utf8','payload':'Utf8'},
    'logs': {'api_id':'Utf8','id':'Utf8','created_at':'Utf8','method':'Utf8','route':'Utf8',
             'status_code':'Int64','duration_ms':'Double','payload':'Utf8'},
    'runs': {'api_id':'Utf8','id':'Utf8','payload':'Utf8'},
    'stats': {'api_id':'Utf8','id':'Utf8','method':'Utf8','route':'Utf8','calls':'Int64',
              'errors':'Int64','avg_duration_ms':'Double','has_example':'Int64','payload':'Utf8'},
}


def schema(ydb=False):
    result=[]
    for name, columns in TABLES.items():
        fields=[f'{key} {typ if ydb else "REAL" if typ=="Double" else "INTEGER" if typ=="Int64" else "TEXT"}'
                for key,typ in columns.items()]
        fields.append('PRIMARY KEY (api_id'+(', id' if name!='apis' else '')+')')
        result.append(f'CREATE TABLE IF NOT EXISTS autodoc_{name} ('+', '.join(fields)+');')
    if not ydb:
        result.append('CREATE INDEX IF NOT EXISTS autodoc_logs_time ON autodoc_logs(api_id, created_at DESC);')
    return '\n'.join(result)


class ProjectStore:
    def __init__(self, legacy):
        self.legacy=legacy
        self.sqlite=isinstance(legacy, SQLiteStore)
        if self.sqlite:
            with legacy._connect() as con:
                con.executescript(schema())
            self.record_migrations()

    def initialize(self):
        if not self.sqlite:
            for statement in schema(True).split(';'):
                if statement.strip(): self.legacy._run(statement+';')
            self.record_migrations()

    def record_migrations(self):
        def record(tx):
            import time
            from .account_identity import OWNER
            for version in ('001-project-store','002-server-auth'):
                if tx.get('auth','migrations',version):continue
                if version=='002-server-auth':
                    # Сохраняем владельцев аккаунтов, существовавших до постоянных сессий.
                    after=''
                    while True:
                        page=tx.page('apis',after=after)
                        if not page:break
                        for item in page:
                            project=json.loads(item['payload']);owner=project.get('owner_id','legacy')
                            if OWNER.fullmatch(owner) and not tx.get('auth','accounts',owner):
                                tx.put('auth','accounts',{'owner_id':owner,'status':'active','epoch':0,'profile':{},'created_at':int(time.time())},owner)
                        after=page[-1]['ident']
                tx.put('auth','migrations',{'version':version},version)
        self.transaction(record)

    def transaction(self, operation, *, read_only=False):
        if self.sqlite:
            with self.legacy._connect() as con:
                con.execute('BEGIN' if read_only else 'BEGIN IMMEDIATE')
                return operation(ProjectTransaction(self, con))
        def run(session):
            with session.transaction() as tx:
                value=operation(ProjectTransaction(self, tx))
                tx.commit()
                return value
        return self.legacy.retry_operation(run,read_only=read_only)

    def get(self, table, api_id, ident=None):
        return self.transaction(lambda tx: tx.get(table,api_id,ident), read_only=True)

    def list(self, table, api_id=None, limit=3000):
        return self.transaction(lambda tx: tx.list(table,api_id,limit), read_only=True)


class ProjectTransaction:
    def __init__(self, repo, connection):
        self.repo,self.connection=repo,connection

    def execute(self, sql, params, types):
        if self.repo.sqlite:
            cursor=self.connection.execute(sql,params)
            if not cursor.description: return []
            keys=[item[0] for item in cursor.description]
            return [dict(zip(keys,row)) for row in cursor.fetchall()]
        declarations=' '.join(f'DECLARE $p{i} AS {typ};' for i,typ in enumerate(types))
        with self.connection.execute(declarations+' '+sql, {f'$p{i}':v for i,v in enumerate(params)}) as results:
            return [dict(row.items()) for result in results for row in result.rows]

    def marker(self, index): return '?' if self.repo.sqlite else f'$p{index}'

    def get(self, table, api_id, ident=None):
        assert table in TABLES
        where='api_id='+self.marker(0)
        params=[api_id]
        if table!='apis':
            where+=' AND id='+self.marker(1)
            params.append(ident)
        rows=self.execute(f'SELECT payload FROM autodoc_{table} WHERE {where};',params,['Utf8']*len(params))
        return json.loads(rows[0]['payload']) if rows else None

    def list(self, table, api_id=None, limit=3000):
        assert table in TABLES
        limit=max(1,min(int(limit),10000))
        requested=limit
        if table in ('specs','runs'):limit=10000
        params=[] if api_id is None else [api_id]
        where='' if api_id is None else ' WHERE api_id='+self.marker(0)
        order=' ORDER BY created_at DESC, id DESC' if table=='logs' else ' ORDER BY api_id' if table=='apis' else ' ORDER BY id DESC'
        rows=self.execute(f'SELECT payload FROM autodoc_{table}{where}{order} LIMIT {limit};',params,['Utf8']*len(params))
        values=[json.loads(row['payload']) for row in rows]
        if table in ('specs','runs'): values.sort(key=lambda row:row.get('created_at',''),reverse=True)
        return values[:requested]

    def put(self, table, api_id, data, ident=None):
        assert table in TABLES
        values={'api_id':api_id, 'id':ident, 'payload':json.dumps(data,ensure_ascii=False,allow_nan=False)}
        if table=='logs':
            values.update({key:data[key] for key in ('created_at','method','route','status_code','duration_ms')})
            values['duration_ms']=float(values['duration_ms'])
        if table=='stats':
            values.update(method=data['method'],route=data['path'],calls=data['count'],errors=data['errors'],
                          avg_duration_ms=float(data['avg_ms']),has_example=int(data['has_example']))
        columns=list(TABLES[table])
        verb='INSERT OR REPLACE' if self.repo.sqlite else 'UPSERT'
        self.execute(f'{verb} INTO autodoc_{table} ('+', '.join(columns)+') VALUES ('+
                     ', '.join(self.marker(i) for i in range(len(columns)))+');',
                     [values[key] for key in columns],list(TABLES[table].values()))

    def clear(self, table, api_id):
        assert table in TABLES and table!='apis'
        self.execute(f'DELETE FROM autodoc_{table} WHERE api_id={self.marker(0)};',[api_id],['Utf8'])

    def remove(self, table, api_id, ident):
        assert table in TABLES and table!='apis'
        self.execute(f'DELETE FROM autodoc_{table} WHERE api_id={self.marker(0)} AND id={self.marker(1)};', [api_id,ident], ['Utf8','Utf8'])

    def page(self, table, api_id=None, after='', limit=500):
        """Однозначный обход по ключам для административных операций."""
        assert table in TABLES
        limit=max(1,min(int(limit),1000))
        if table=='apis':
            where=f'api_id>{self.marker(0)}'; params=[after]; order='api_id'
        else:
            if api_id is None:raise ValueError('Namespace required')
            where=f'api_id={self.marker(0)} AND id>{self.marker(1)}';params=[api_id,after];order='id'
        return self.execute(f'SELECT {order} AS ident,payload FROM autodoc_{table} WHERE {where} ORDER BY {order} LIMIT {limit};',params,['Utf8']*len(params))

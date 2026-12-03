# Автоматизированные проверки аккаунтов и сессий.
"""Регрессионные проверки постоянных аккаунтов и сессий; реальная SQLite, имитация OAuth."""
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest
from api_autodoc import accounts, yandex_id
from api_autodoc.administration import change_account, cleanup, delete_account
from api_autodoc.platform import repo, generate_project
from api_autodoc.service import dispatch
from api_autodoc.stores import SQLiteStore
from test_platform import system, spec, data, log
from test_yandex_id import oauth_system, call, login, start


def test_logout_revokes_copied_cookie_and_all_devices(oauth_system, monkeypatch):
    a,owner=login(oauth_system,monkeypatch,'111');b,_=login(oauth_system,monkeypatch,'111');c,_=login(oauth_system,monkeypatch,'222')
    assert call(oauth_system,'DELETE','/api/session',headers=a)['statusCode']==200
    assert call(oauth_system,'GET','/api/session',headers=a)['statusCode']==401
    assert call(oauth_system,'GET','/api/projects',headers=b)['statusCode']==200
    d,_=login(oauth_system,monkeypatch,'111')
    assert call(oauth_system,'DELETE','/api/session',{'all_sessions':True},b)['statusCode']==200
    for h in (a,b,d):assert call(oauth_system,'GET','/api/projects',headers=h)['statusCode']==401
    assert call(oauth_system,'GET','/api/projects',headers=c)['statusCode']==200
    # После отзыва сессии новый вход остаётся возможным.
    assert login(oauth_system,monkeypatch,'111')[1]==owner


def test_session_absolute_expiry_and_no_personal_data_in_cookie(oauth_system, monkeypatch):
    clock=[1800000000];monkeypatch.setattr(accounts.time,'time',lambda:clock[0])
    a,owner=login(oauth_system,monkeypatch,'111')
    assert owner not in a['Cookie'] and 'Private' not in a['Cookie']
    token=a['Cookie'].split('.')[1]
    records=repo(oauth_system[1]).list('auth','sessions')
    assert token not in json.dumps(records) and len(records)==1
    assert records[0]['id']==accounts.hash_token(token)
    initial=clock[0]
    for _ in range(7):
        clock[0]+=accounts.IDLE_TTL-1
        r=call(oauth_system,'GET','/api/session',headers=a);s=data(r)
        a['Cookie']=r['headers']['Set-Cookie'].split(';')[0]
        assert s['expires_at']<=initial+accounts.ABSOLUTE_TTL
    clock[0]=initial+accounts.ABSOLUTE_TTL
    assert call(oauth_system,'GET','/api/projects',headers=a)['statusCode']==401
    assert cleanup(oauth_system)['sessions']==1


def test_code_limiter_shared_across_connections_and_recovery(system, monkeypatch):
    clock=[1800000000];monkeypatch.setattr(accounts.time,'time',lambda:clock[0])
    cfg,store,*rest=system
    second=(cfg,SQLiteStore(store.path),*rest)
    for i in range(accounts.CODE_LIMIT):
        assert call(system if i%2 else second,'POST','/api/session',{'token':'bad'})['statusCode']==403
    assert call(second,'POST','/api/session',{'token':cfg.admin_token})['statusCode']==429
    clock[0]+=accounts.CODE_WINDOW
    assert call(system,'POST','/api/session',{'token':cfg.admin_token})['statusCode']==200


def test_oauth_state_single_use_even_under_parallel_callbacks(oauth_system,monkeypatch):
    q,h=start(oauth_system);seen=[]
    def provider(url,*a,**kw):
        seen.append(url)
        return {'access_token':'token','client_id':'folio-client','id':'111'}
    monkeypatch.setattr(yandex_id,'request_json',provider)
    query=urlencode({'state':q['state'][0],'code':'one'})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:call(oauth_system,'GET','/auth/yandex/callback',headers=h,query=query),range(4)))
    assert [r['headers']['Location'] for r in results].count('/')==1
    assert [r['headers']['Location'] for r in results].count('/login?oauth=state')==3
    assert len(seen)==2


def test_account_block_and_unblock(oauth_system,monkeypatch):
    h,owner=login(oauth_system,monkeypatch,'111');other,_=login(oauth_system,monkeypatch,'222')
    p=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},h),201)
    path='/api/projects/'+p['api_id'];key={'X-Ingest-Key':p['ingest_key']}
    assert call(oauth_system,'POST',path+'/logs',log(),key)['statusCode']==200
    assert change_account(oauth_system,owner,'block')['status']=='blocked'
    assert call(oauth_system,'GET',path,headers=h)['statusCode']==401
    assert call(oauth_system,'POST',path+'/logs',log('two'),key)['statusCode']==403
    assert call(oauth_system,'GET',path,headers=other)['statusCode']==404
    q,cookie=start(oauth_system)
    monkeypatch.setattr(yandex_id,'request_json',lambda *a,**kw:{'access_token':'token','client_id':'folio-client','id':'111'})
    blocked=call(oauth_system,'GET','/auth/yandex/callback',headers=cookie,query=urlencode({'state':q['state'][0],'code':'one'}))
    assert blocked['headers']['Location']=='/login?oauth=blocked'
    change_account(oauth_system,owner,'unblock')
    assert call(oauth_system,'GET',path,headers=h)['statusCode']==401
    fresh,_=login(oauth_system,monkeypatch,'111')
    assert call(oauth_system,'GET',path,headers=fresh)['statusCode']==200
    assert change_account(oauth_system,owner,'revoke')['status']=='active'
    assert call(oauth_system,'GET',path,headers=fresh)['statusCode']==401
    assert len(repo(oauth_system[1]).list('auth','audit'))==3


def test_account_delete_cleans_projects_without_touching_others(oauth_system,monkeypatch):
    a,owner=login(oauth_system,monkeypatch,'111');b,_=login(oauth_system,monkeypatch,'222')
    p=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},a),201)
    other=data(call(oauth_system,'POST','/api/projects',{'spec':spec('Other')},b),201)
    ident=p['api_id'];path='/api/projects/'+ident
    call(oauth_system,'POST',path+'/logs',log(),{'X-Ingest-Key':p['ingest_key']})
    generate_project(oauth_system,ident)
    assert delete_account(oauth_system,owner)['mode']=='dry-run'
    assert call(oauth_system,'GET',path,headers=a)['statusCode']==200
    assert delete_account(oauth_system,owner,True)['status']=='deleted'
    repository=repo(oauth_system[1]);assert repository.get('apis',ident)['status']=='deleted'
    for table in ('logs','runs','specs','stats'):assert not repository.list(table,ident)
    assert not (oauth_system[2].root/'apis'/ident).exists()
    assert call(oauth_system,'GET',path,headers=a)['statusCode']==401
    assert call(oauth_system,'GET','/api/projects/'+other['api_id'],headers=b)['statusCode']==200
    assert 'profile' not in repository.get('auth','accounts',owner)
    assert not any(r['owner_id']==owner for r in repository.list('auth','sessions'))
    assert delete_account(oauth_system,owner,True)['status']=='deleted'


def test_migration_idempotent_and_old_signed_cookie_rejected(oauth_system):
    cfg,store,*_=oauth_system;owner='yandex-'+'a'*64
    repository=repo(store)
    repository.transaction(lambda tx:tx.put('apis','old',{'api_id':'old','owner_id':owner,'status':'active','name':'Existing'}))
    # Имитируем исходную базу обновления аккаунтов, в которой не было таблицы авторизации.
    with store._connect() as con:con.execute('DROP TABLE autodoc_auth')
    new_store=SQLiteStore(store.path);new_repo=repo(new_store);new_repo.initialize();new_repo.record_migrations()
    assert new_repo.get('apis','old')['name']=='Existing'
    assert new_repo.get('auth','accounts',owner)['status']=='active'
    assert {r['version'] for r in new_repo.list('auth','migrations')}=={'001-project-store','002-server-auth'}
    payload=f'{int(accounts.time.time())+86400}.'+'b'*48+'.'+owner
    signature=hmac.new(cfg.session_secret.encode(),payload.encode(),hashlib.sha256).hexdigest()
    assert call((cfg,new_store,*oauth_system[2:]),'GET','/api/session',headers={'Cookie':'autodoc_session='+payload+'.'+signature})['statusCode']==401


def test_parallel_accounts_keep_distinct_projects(oauth_system,monkeypatch):
    a,_=login(oauth_system,monkeypatch,'111');b,_=login(oauth_system,monkeypatch,'222')
    def create(item):
        i,h=item
        return data(call(oauth_system,'POST','/api/projects',{'spec':spec('Project '+str(i))},h),201)['api_id']
    with ThreadPoolExecutor(max_workers=4) as pool:ids=list(pool.map(create,[(i,a if i%2 else b) for i in range(8)]))
    for h,wanted in [(a,ids[1::2]),(b,ids[::2])]:
        assert set(p['api_id'] for p in data(call(oauth_system,'GET','/api/projects',headers=h))['projects'])==set(wanted)


def test_account_deletion_retry_after_storage_failure(oauth_system,monkeypatch):
    from api_autodoc.platform import APIError
    h,owner=login(oauth_system,monkeypatch,'111')
    p=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},h),201)
    files=oauth_system[2];original=files.delete_prefix
    def fail(prefix):raise OSError('test failure')
    monkeypatch.setattr(files,'delete_prefix',fail)
    with pytest.raises(APIError):delete_account(oauth_system,owner,True)
    assert repo(oauth_system[1]).get('auth','accounts',owner)['status']=='deleting'
    assert call(oauth_system,'GET','/api/projects',headers=h)['statusCode']==401
    monkeypatch.setattr(files,'delete_prefix',original)
    assert delete_account(oauth_system,owner,True)['status']=='deleted'
    assert not (files.root/'apis'/p['api_id']).exists()


def test_block_prevents_new_generation_chunk(oauth_system,monkeypatch):
    from api_autodoc.generation_jobs import start_job,process_chunk,get_job
    h,owner=login(oauth_system,monkeypatch,'111')
    p=data(call(oauth_system,'POST','/api/projects',{'spec':spec()},h),201);ident=p['api_id']
    job=start_job(oauth_system,ident,schedule=False);job_id=job['job_id'];ticket=get_job(oauth_system,ident,job_id)['_ticket']
    change_account(oauth_system,owner,'block')
    assert process_chunk(oauth_system,ident,job_id,ticket)['status']=='canceled'
    assert repo(oauth_system[1]).get('apis',ident).get('active_job_id') is None
    assert delete_account(oauth_system,owner,True)['status']=='deleted'

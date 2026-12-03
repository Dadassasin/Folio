# Автоматизированные проверки жизненного цикла ключей подключения.
"""Жизненный цикл ключа: отложенная выдача в интерфейсе, совместимость и неизменная политика конфиденциальности."""
from dataclasses import replace
from test_platform import system, create, call, data, log
from api_autodoc.platform import repo, digest
from api_autodoc.service import dispatch
from test_folio_login import Elements


def test_deferred_key_is_created_only_after_valid_proxy_configuration(system):
    p=create(system,defer_key=True)
    base='/api/projects/'+p['api_id']
    assert p['key_configured'] is False and 'ingest_key' not in p
    assert call(system,'PATCH',base,{'base_url':'http://127.0.0.1:8101','proxy_enabled':True})['statusCode']==400
    assert not repo(system[1]).get('apis',p['api_id'])['ingest_hash']
    r=data(call(system,'PATCH',base,{'base_url':'https://example.com/v1','proxy_enabled':True}))
    key=r['ingest_key'];assert r['key_configured'] and len(key)>32
    assert repo(system[1]).get('apis',p['api_id'])['ingest_hash']==digest(key)
    for path in (base,'/api/projects'):
        result=call(system,'GET',path);assert key not in result['body'] and 'ingest_hash' not in result['body']
    r=data(call(system,'PATCH',base,{'base_url':'https://example.org/v2','proxy_enabled':True}))
    assert 'ingest_key' not in r
    assert data(call(system,'PATCH',base,{'proxy_enabled':False}))['key_configured']
    assert 'ingest_key' not in data(call(system,'PATCH',base,{'proxy_enabled':True}))
    assert data(dispatch('POST',base+'/logs',log(),{'X-Ingest-Key':key},deps=system))['imported']==1


def test_initialize_does_not_rotate_existing_key_and_manual_rotation_is_explicit(system):
    p=create(system,defer_key=True);base='/api/projects/'+p['api_id']
    assert dispatch('POST',base+'/token',{'initialize':True},deps=system)['statusCode']==401
    key=data(call(system,'POST',base+'/token',{'initialize':True}))['ingest_key']
    assert call(system,'POST',base+'/token',{'initialize':True})['statusCode']==409
    assert data(dispatch('POST',base+'/logs',log(),{'X-Ingest-Key':key},deps=system))['imported']==1
    key2=data(call(system,'POST',base+'/token',{}))['ingest_key']
    assert key2!=key
    assert dispatch('POST',base+'/logs',log('two'),{'X-Ingest-Key':key},deps=system)['statusCode']==403
    assert data(dispatch('POST',base+'/logs',log('two'),{'X-Ingest-Key':key2},deps=system))['imported']==1


def test_existing_key_remains_valid_and_settings_do_not_change_proxy(system):
    p=create(system,base_url='https://example.com');base='/api/projects/'+p['api_id']
    assert p['key_configured'] and p['ingest_key']
    assert 'ingest_key' not in data(call(system,'PATCH',base,{'proxy_enabled':True}))
    settings=data(call(system,'PATCH',base,{'name':'Renamed','capture_bodies':True,'body_fields':[]}))
    assert settings['base_url']=='https://example.com' and settings['proxy_enabled']
    assert settings['capture_bodies'] and settings['body_fields']==[]
    assert data(dispatch('POST',base+'/logs',log(),{'X-Ingest-Key':p['ingest_key']},deps=system))['imported']==1
    assert call(system,'PATCH',base,{'base_url':'http://127.0.0.1:8101','proxy_enabled':True})['statusCode']==400
    assert 'PROXY_LOCAL_PORT' in call(system,'PATCH',base,{'base_url':'http://127.0.0.1:8101','proxy_enabled':True})['body']


def test_ui_no_duplicate_address_or_early_key_disclosure(system):
    e=Elements(dispatch('GET','/projects/tasks-demo',deps=system)['body']).elements
    assert 'settingUrl' not in e and 'proxyTarget' in e
    assert 'hidden' in e['keyValue'] and 'hidden' in e['rotateConfirm']
    assert e['revealIngestKey']['aria-pressed']=='false'
    assert 'firstKey' not in Elements(dispatch('GET','/connect',deps=system)['body']).elements

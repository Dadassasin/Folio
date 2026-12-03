# Автоматизированные проверки публичного доступа и итоговой приёмки.
import json
from test_platform import system, call, create, data, log
from api_autodoc.platform import generate_project
from api_autodoc.service import dispatch


def test_share_private_by_default_read_only_rotate_revoke(system):
    p=create(system); aid=p['api_id']; base='/api/projects/'+aid
    assert data(call(system,'GET',base+'/share'))['token']==''
    assert call(system,'POST',base+'/share',{'mode':'enable'})['statusCode']==409
    assert dispatch('GET',base+'/share',deps=system)['statusCode']==401
    data(call(system,'POST',base+'/logs',log(path='/users/me',response_body={'private':'DO_NOT_PUBLISH_123'})))
    generate_project(system,aid)
    token=data(call(system,'POST',base+'/share',{'mode':'enable'}))['token']
    assert len(token)==43
    assert token not in json.dumps(data(call(system,'GET',base)))
    path='/share/'+aid+'/'+token
    result=dispatch('GET',path,deps=system)
    assert result['statusCode']==200,result['body'][:300]
    assert 'DO_NOT_PUBLISH_123' not in result['body']
    assert p['ingest_key'] not in result['body']
    assert result['headers']['Cache-Control']=='no-store'
    assert dispatch('GET','/projects/'+aid+'/docs',deps=system)['statusCode']==401
    new=data(call(system,'POST',base+'/share',{'mode':'rotate'}))['token']
    assert new!=token
    assert dispatch('GET',path,deps=system)['statusCode']==404
    assert dispatch('GET','/share/'+aid+'/'+new,deps=system)['statusCode']==200
    data(call(system,'POST',base+'/share',{'mode':'disable'}))
    assert dispatch('GET','/share/'+aid+'/'+new,deps=system)['statusCode']==404

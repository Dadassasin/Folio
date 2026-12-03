# Автоматизированные проверки аналитики, импорта и постраничного просмотра.
import json
from urllib.parse import urlencode
import pytest
from test_platform import system,create,call,data,log
from api_autodoc.platform import repo,ingest
from api_autodoc.service import dispatch


def request(system,project,action,query=''):
    return data(dispatch('GET','/api/projects/'+project['api_id']+'/'+action,headers={'X-Admin-Token':'local-test-secret'},deps=system,query=query))


def test_full_history_and_server_paging(system):
    p=create(system);other=create(system,'Other')
    # 3101 запись, включая 101 наиболее раннюю запись, ранее исключавшуюся из статистики.
    for offset in range(0,3101,100):
        rows=[log(f'row-{i:05}',duration_ms=i,status_code=503 if i<101 else 200,timestamp='2026-11-23T12:00:00Z' if i<101 else '2026-11-24T12:00:00Z') for i in range(offset,min(offset+100,3101))]
        assert ingest(system,p['api_id'],rows)['imported']==len(rows)
    ingest(system,other['api_id'],[log('foreign',duration_ms=999)])
    stats=request(system,p,'stats');assert stats['activity_summary']=={'count':3101,'errors':101,'avg_ms':1550.,'unknown_count':0}
    assert stats['latency']=={'p50':1550.,'p95':2945.,'p99':3069.}
    assert stats['sample_limit'] is None and not stats['possibly_truncated']
    assert sum(d['calls'] for d in stats['by_day'])==3101
    page=request(system,p,'logs','page=125&size=25');assert page['total']==3101 and page['pages']==125 and len(page['logs'])==1 and page['logs'][0]['request_id']=='row-00000'
    error=request(system,p,'logs','status=5&sort=slow&size=10&page=11');assert error['total']==101 and error['logs'][0]['request_id']=='row-00000'
    q=urlencode({'from':'2026-11-23T00:00:00Z','to':'2026-11-23T23:59:59Z','min_ms':'50'})
    assert request(system,p,'stats',q)['activity_summary']['count']==51
    assert request(system,p,'logs','q=row-00000')['total']==1
    assert request(system,p,'logs','metadata=1&size=500')['logs'][0].get('response_json') is None


def test_large_import_preview_partial_retry_and_sources(system):
    p=create(system);base='/api/projects/'+p['api_id'];rows=[log(f'import-{i}') for i in range(250)]+[{},log('import-1')]
    body={'format':'json','content':json.dumps(rows)}
    preview=data(call(system,'POST',base+'/logs/preview',body));assert (preview['valid'],preview['skipped'],preview['invalid'])==(250,1,1)
    result=data(call(system,'POST',base+'/logs/import',body));assert (result['imported'],result['skipped'],result['invalid'])==(250,1,1);assert result['errors'][0]['index']==251
    retry=data(call(system,'POST',base+'/logs/import',body));assert retry['imported']==0 and retry['skipped']==251
    ingest(system,p['api_id'],[log('proxy-timeout',status_code=504)],source='proxy',proxy_error='timeout')
    assert request(system,p,'logs','source=import')['total']==250
    assert request(system,p,'stats','source=proxy')['proxy_errors']==1


def test_delete_period_confirmation_isolation_and_revision(system):
    p=create(system);other=create(system,'Other');base='/api/projects/'+p['api_id']
    ingest(system,p['api_id'],[log('first',timestamp='2026-11-23T12:00:00Z'),log('second')]);ingest(system,other['api_id'],[log('foreign')])
    bad=call(system,'DELETE',base+'/logs',{'scope':'all','confirm':'wrong'});assert bad['statusCode']==400
    bad=call(system,'DELETE',base+'/logs',{'scope':'period','confirm':p['name']});assert bad['statusCode']==400
    result=data(call(system,'DELETE',base+'/logs',{'scope':'period','from':'2026-11-23T00:00:00Z','to':'2026-11-23T23:59:59Z','confirm':p['name']}));assert result=={'deleted':1,'remaining':1}
    assert request(system,other,'logs')['total']==1
    assert request(system,p,'logs')['journal_revision']==2
    assert data(call(system,'GET',base))['log_count']==1
    assert data(call(system,'DELETE',base+'/logs',{'scope':'one','request_id':'second','confirm':p['name']}))['remaining']==0
    assert request(system,p,'stats')['activity_summary']['avg_ms'] is None


@pytest.mark.parametrize('query',['page=0','size=1000','status=6','min_ms=NaN','sort=evil','from=2026-01-01','source=evil','page=1&page=2'])
def test_invalid_query(system,query):
    p=create(system);result=dispatch('GET','/api/projects/'+p['api_id']+'/logs',headers={'X-Admin-Token':'local-test-secret'},deps=system,query=query)
    assert result['statusCode']==400

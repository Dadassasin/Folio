# Автоматизированные проверки активности и статистики.
from test_platform import system,create,call,data,log


def test_activity_counts_unknown_errors_and_all_durations(system):
    p=create(system); base='/api/projects/'+p['api_id']
    for row in [log('known',duration_ms=10),log('unknown','/outside',status_code=503,duration_ms=50)]:
        assert data(call(system,'POST',base+'/logs',row))['imported']==1
    stats=data(call(system,'GET',base+'/stats'))
    assert stats['total_requests']==1
    assert stats['activity_summary']=={'count':2,'errors':1,'avg_ms':30.0,'unknown_count':1}
    assert stats['sample_size']==2


def test_activity_empty_does_not_report_zero_latency(system):
    p=create(system)
    stats=data(call(system,'GET','/api/projects/'+p['api_id']+'/stats'))
    assert stats['activity_summary']=={'count':0,'errors':0,'avg_ms':None,'unknown_count':0}

# Автоматизированные проверки исправлений облачного режима и отбора примеров.
"""Регрессионные проверки декабрьской приёмки облачного сервиса."""
import json
from datetime import datetime, timezone
from api_autodoc.analyzer import calculate,parse_spec
from api_autodoc.activity import timeline
from api_autodoc.platform import generate_project,repo
from api_autodoc.generator import render_html
from test_platform import system,create,call,data,log,spec


def test_examples_prefer_verified_and_never_promote_bad_bodies():
    contract=parse_spec(json.dumps(spec()))
    def row(ident,state,body,historical=False):
        return {'method':'GET','route':'/users/{id}','status_code':200,'duration_ms':1,'created_at':'2026-12-02T16:00:00Z','request_id':ident,'request_json':'null','response_json':json.dumps(body),'contract_check':{'state':state},'_historical_violation':historical}
    rows=[row('a','violation',{}),row('b','partial',{'id':2}),row('c','valid',{'id':3}),row('d','valid',{'id':4},True)]
    ep=next(e for e in calculate(contract,rows)['endpoints'] if e['path']=='/users/{id}')
    assert ep['count']==4 and ep['examples'][0]['response']=={'id':3}
    assert len(ep['examples'])==1
    ep=next(e for e in calculate(contract,[rows[0],rows[3]])['endpoints'] if e['path']=='/users/{id}')
    assert ep['count']==2 and ep['examples']==[]


def test_activity_revision_and_timeline(system):
    p=create(system);root='/api/projects/'+p['api_id']
    a=data(call(system,'GET',root+'/logs/revision'))
    assert data(call(system,'POST',root+'/logs',log('new')))['imported']==1
    b=data(call(system,'GET',root+'/logs/revision'))
    assert b['log_count']==a['log_count']+1 and b['journal_revision']!=a['journal_revision']
    assert data(call(system,'POST',root+'/logs',log('new')))['skipped']==1
    assert data(call(system,'GET',root+'/logs/revision'))==b
    t=timeline([{'created_at':'2026-12-02T16:30:01Z','status_code':200},{'created_at':'2026-12-02T16:32:10Z','status_code':404}])
    assert len(t['buckets'])>=6 and sum(b['calls'] for b in t['buckets'])==2 and sum(b['errors'] for b in t['buckets'])==1
    assert any(not b['calls'] for b in t['buckets'])


def test_document_republication_and_ownership(system):
    p=create(system);aid=p['api_id'];root='/api/projects/'+aid
    generate_project(system,aid)
    old=data(call(system,'GET',root))['published']['run_id']
    def reset(tx):
        row=tx.get('apis',aid);row['last_generation_at']=0;tx.put('apis',aid,row)
    repo(system[1]).transaction(reset)
    generate_project(system,aid)
    assert data(call(system,'GET',root))['published']['run_id']!=old
    assert data(call(system,'POST',root+'/runs/'+old+'/restore',{}))['run_id']==old
    assert data(call(system,'GET',root))['published']['run_id']==old
    other=create(system,'Other','/other')
    assert call(system,'POST','/api/projects/'+other['api_id']+'/runs/'+old+'/restore',{})['statusCode']==404


def test_new_document_tabs_and_no_unused_navigation():
    html=render_html(calculate(parse_spec(json.dumps(spec())),[]),'OpenAPI')
    assert all(f'data-ep-panel="{key}"' in html for key in ('request','response','examples','activity'))
    assert 'К началу документации' not in html and '>Справочник<' not in html


def test_grouped_observations_preserve_facts_and_ai_notes():
    doc=calculate(parse_spec(json.dumps(spec())),[])
    ep=doc['endpoints'][0]
    ep['count']=1
    ep['contract_findings']=[{'direction':'request','code':'type','path':'$.title','count':1,'label':'Несовпадение типа'}, {'direction':'response','code':'required','path':'$.id','count':1,'label':'Отсутствует обязательное поле'}]
    ep['ai_enrichment']={'observations':[{'index':0,'description':'Проверяемое пояснение'}]}
    html=render_html(doc,'OpenAPI')
    assert 'class="doc-observation-group"' in html and '$.title' in html and '$.id' in html
    assert 'Дополнительные пояснения' in html and 'Проверяемое пояснение' in html
    assert 'data-copy-anchor' not in html and 'Копировать ссылку на метод' not in html

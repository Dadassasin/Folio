# Автоматизированные проверки подключения API.
"""Этап 8: экран создания проекта и контракт серверной валидации."""
from test_platform import system, call, data, spec
from test_folio_login import Elements
from api_autodoc.service import dispatch
import json


def test_connect_initial_state(system):
    elements=Elements(dispatch('GET','/connect',deps=system)['body']).elements
    assert elements['chooseSpec']['type']=='button'
    assert elements['specFile']['accept']=='.yaml,.yml,.json'
    assert 'disabled' in elements['connectSubmit']
    for ident in ('selectedFile','textArea','validation','connectOptions','connectFeedback','connectSuccess'):
        assert 'hidden' in elements[ident]
    assert elements['sourceFile']['aria-pressed']=='true'
    assert elements['sourceText']['aria-pressed']=='false'
    assert 'connectEditor' not in Elements(dispatch('GET','/',deps=system)['body']).elements


def test_connect_validation_does_not_create_project(system):
    contract=spec('Imported API');contract['servers']=[{'url':'https://example.com/v1'}]
    r=data(call(system,'POST','/api/spec/validate',{'yaml':json.dumps(contract)}))
    assert r['title']=='Imported API' and r['endpoints']==2 and r['base_url']=='https://example.com/v1'
    assert data(call(system,'GET','/api/projects'))['projects']==[]
    p=data(call(system,'POST','/api/projects',{'yaml':json.dumps(contract),'name':'Custom title'}),201)
    assert p['name']=='Custom title' and p['base_url']=='https://example.com/v1'

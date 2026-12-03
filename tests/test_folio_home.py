# Автоматизированные проверки главной страницы.
"""Разметка главной страницы и фактический контракт данных списка."""
from test_platform import system, call, data, create, spec
from test_folio_login import Elements
from api_autodoc.service import dispatch
from api_autodoc.platform import generate_project


def test_home_markup_only_on_home(system):
    html=dispatch('GET','/',deps=system)['body']
    elements=Elements(html).elements
    assert 'projectsHome' in elements
    assert elements['projectSearch']['type']=='search'
    assert elements['projectList']['aria-busy']=='true'
    assert 'hidden' in elements['projectTools']
    assert 'hidden' in elements['projectCleanup']
    assert 'hidden' in elements['application']
    assert 'projectsHome' not in Elements(dispatch('GET','/connect',deps=system)['body']).elements


def test_home_statuses_are_backend_data(system):
    a=create(system,'Current');b=create(system,'Stale');c=create(system,'New')
    generate_project(system,a['api_id']);generate_project(system,b['api_id'])
    changed=spec('Stale');changed['info']['version']='2.0'
    data(call(system,'POST','/api/projects/'+b['api_id']+'/spec',{'spec':changed}),200)
    projects={p['api_id']:p for p in data(call(system,'GET','/api/projects'))['projects']}
    assert projects[a['api_id']]['documentation_state']=='current'
    assert projects[b['api_id']]['documentation_state']=='stale'
    assert projects[c['api_id']]['documentation_state']=='missing'
    assert projects[b['api_id']]['version']=='2.0'

# Автоматизированные проверки предпросмотра и опубликованных документов.
"""Общий закрытый предпросмотр, читаемый контракт и неизменяемые опубликованные документы."""
import json
from api_autodoc.service import dispatch
from api_autodoc.platform import repo, generate_project
from api_autodoc.analyzer import parse_spec, calculate
from api_autodoc.generator import render_html, render_markdown
from test_platform import system, call, create, data


def test_preview_is_authenticated_and_does_not_generate(system):
    p=create(system,base_url='https://api.example.test/v1')
    root='/api/projects/'+p['api_id']
    assert dispatch('GET',root+'/document-preview',deps=system)['statusCode']==401
    assert call(system,'GET',root+'/document-preview')['statusCode']==200
    page=call(system,'GET',root+'/document-preview')['body']
    assert 'data-endpoint-nav' in page and 'Предпросмотр OpenAPI' in page
    assert 'Ответы по OpenAPI' not in page and 'Фактические HTTP-статусы:' not in page
    assert 'https://api.example.test/v1' in page
    assert 'выберите адрес API вручную' not in page
    assert data(call(system,'GET',root+'/runs'))['runs']==[]
    assert data(call(system,'GET',root))['published'] is None
    assert call(system,'GET','/projects/'+p['api_id']+'/docs')['statusCode']==404
    generate_project(system,p['api_id'])
    published=call(system,'GET','/projects/'+p['api_id']+'/docs')['body']
    assert 'Ответы по OpenAPI' in published
    assert 'Предпросмотр OpenAPI' not in published
    assert 'data-endpoint-nav' in published
    call(system,'GET',root+'/document-preview')
    assert call(system,'GET','/projects/'+p['api_id']+'/docs')['body']==published


def test_metadata_servers_and_warnings_are_presentation_only():
    raw={'openapi':'3.0.3','info':{'title':'Demo','version':'1','contact':{'name':'Support','email':'help@example.test'},'license':{'name':'MIT'}},'servers':[{'url':'https://{region}.example.test/v1','variables':{'region':{'default':'eu','enum':['eu','us']}}}], 'paths':{'/x':{'get':{'operationId':'readX','responses':{'200':{'description':'OK'}}}}}}
    spec=parse_spec(json.dumps(raw));doc=calculate(spec,[])
    doc['base_url']='https://eu.example.test/v1'
    doc['compatibility']['warnings']+=['Если абсолютный адрес не указан на уровне метода или пути, выберите адрес API вручную.','Настоящее замечание']
    html=render_html(doc,'OpenAPI');md=render_markdown(doc)
    for output in (html,md):
        for token in ('Support','MIT','help@example.test','https://eu.example.test/v1','https://us.example.test/v1','readX','Настоящее замечание'):assert token in output
        for token in ('variants_truncated','"usable"','"issues"','выберите адрес API вручную'):assert token not in output
    assert 'usable' in doc['servers'][0]  # Перечень источников сохраняется.
    assert doc['compatibility']['warnings']
    assert 'class="doc-contract-info"' in html

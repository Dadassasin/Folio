# Автоматизированные проверки отображения документации.
"""Общий интерфейс чтения сохраняет фактические контракты и ссылки."""
from api_autodoc.generator import render_html
from test_ui import sample_doc
from html.parser import HTMLParser

class Links(HTMLParser):
    def __init__(self, markup):
        super().__init__();self.ids=set();self.targets=[];self.feed(markup)
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if 'id' in a:self.ids.add(a['id'])
        if tag=='a' and a.get('href','').startswith('#schema-'):self.targets.append(a['href'][1:])

def test_document_navigation_and_real_schema_targets():
    doc=sample_doc();ep=doc['endpoints'][1]
    ep['request_details']={'content_type':'application/json','required':True,'schema':{'type':'object','properties':{'name':{'type':'string'}},'required':['name']}}
    ep['response_details'][0]['body']={'content_type':'application/json','schema':{'type':'object'}}
    html=render_html(doc,'Без ИИ');links=Links(html)
    assert 'class="folio-doc"' in html and 'Первый запрос к API' not in html
    assert len(links.targets)==2 and len(set(links.targets))==2 and set(links.targets)<=links.ids
    assert 'data-clear-doc-search' in html and 'data-method-count' in html
    assert 'aria-label="Статистика API"' in html

def test_no_empty_schema_navigation():
    html=render_html(sample_doc(),'Без ИИ')
    assert '<a class="nav-link" href="#schemas">Схемы данных</a>' not in html
    assert 'id="schemas" class="schemas section" hidden' in html

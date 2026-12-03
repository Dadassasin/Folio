# Автоматизированные проверки экспорта HTML и Markdown.
import json
from html.parser import HTMLParser
from api_autodoc.analyzer import parse_spec, calculate
from api_autodoc.generator import render_html, render_markdown
from test_ui import sample_doc
from test_platform import system,call,create,data


class DocumentLinks(HTMLParser):
    def __init__(self, text):
        super().__init__();self.ids=set();self.hrefs=[];self.external=[];self.feed(text)
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if attrs.get('id'):self.ids.add(attrs['id'])
        if tag=='a':self.hrefs.append(attrs.get('href',''))
        if tag in ('script','link','img','iframe'):
            for attr in ('src','href'):
                if attrs.get(attr) and not attrs[attr].startswith('data:'):self.external.append(attrs[attr])


def test_export_has_only_internal_links_and_no_service_chrome():
    doc=sample_doc();doc.update(api_id='private-project',spec_id='private-spec',platform_base_url='https://folio.example.test')
    page=render_html(doc,'Без ИИ');links=DocumentLinks(page)
    assert all(h.startswith('#') and h[1:] in links.ids for h in links.hrefs)
    assert not links.external
    assert 'class="site-header"' not in page and 'Скачать OpenAPI</a>' not in page
    assert 'private-project' not in page and 'private-spec' not in page
    assert 'body.folio-doc {background:#fff;' in page
    assert 'data-copy-anchor=' not in page and 'Копировать ссылку на метод' not in page
    assert page.count('Источник описаний: OpenAPI.')==1


def test_md_tables_metadata_and_media_formats_without_internal_records():
    raw={'openapi':'3.0.3','info':{'title':'Example','version':'1','description':'Исходное описание'},'components':{'schemas':{'Task':{'type':'object'}}},'paths':{'/x':{'post':{'summary':'Создание','parameters':[{'name':'id','in':'query','schema':{'type':'string','maxLength':30},'description':'A | B'}],'requestBody':{'description':'Нужные данные','content':{'application/json':{'schema':{'type':'object','properties':{'name':{'type':'string','description':'Имя'}}},'example':{}},'text/plain':{'schema':{'type':'string'}}}},'responses':{'200':{'description':'OK','content':{'application/json':{'schema':{'type':'object','properties':{'ok':{'type':'boolean'}}}}}}}}}}}
    doc=calculate(parse_spec(json.dumps(raw)),[]);doc.update(api_id='private-project',spec_id='private-spec',api_name='Example',base_url='https://api.example.test')
    doc['ai_overview_text']='Исходное описание.'
    md=render_markdown(doc)
    assert md.count('Исходное описание')==1 and md.count('# Example')==1
    assert 'private-project' not in md and 'private-spec' not in md and '"alternatives"' not in md
    assert '| Имя | Расположение | Тип | Обязательный | Описание |' in md and 'A \\| B' in md
    assert 'maxLength' in md and 'Нужные данные' in md and 'text/plain' in md
    assert '## Схемы данных' in md and '](#data-schemas)' in md
    assert '## Содержание' in md and '](#'+doc['endpoints'][0]['anchor']+')' in md
    assert '2026-' not in md.split('Дата генерации: ',1)[1].splitlines()[0]
    assert '## Статистика использования API' not in md


def test_real_empty_json_bodies_and_204_are_not_confused_with_absence():
    doc=sample_doc();doc['endpoints'][0]['examples']=[{'status':200,'request':{},'response':False},{'status':204,'request':[], 'response':None},{'status':400,'request':0,'response':None}]
    md=render_markdown(doc);html=render_html(doc,'Без ИИ')
    for value in ('{}','[]','0','false'):
        assert '\n'+value+'\n' in md and ('<code>'+value+'</code>') in html
    assert 'Тело ответа отсутствует.' in md and 'Зафиксирован только HTTP-статус.' in md
    assert 'HTTP 204: тело ответа отсутствует.' in html and 'Зафиксирован только HTTP-статус.' in html


def test_md_escapes_untrusted_prose_and_uses_safe_code_fences():
    doc=sample_doc();doc['description']='[click](javascript:alert(1)) <img src=x onerror=alert(1)>\n# unexpected'
    doc['endpoints'][0]['examples']=[{'status':200,'request':None,'response':{'literal':'`````'}}]
    md=render_markdown(doc)
    assert '<img' not in md and '&lt;img' in md and '\\[click\\]' in md and '\\# unexpected' in md
    assert '``````json\n' in md and '"literal": "`````"' in md


def test_project_actions_remove_separate_button_but_keep_export_routes(system):
    project=create(system);ident=project['api_id']
    page=call(system,'GET','/projects/'+ident)['body']
    assert 'id="openDocument"' not in page
    assert 'id="downloadHTML"' in page and 'id="downloadMarkdown"' in page and 'id="downloadSpec"' in page
    # Предпросмотр и ранее опубликованные документы по-прежнему используют те же маршруты.
    assert call(system,'GET','/api/projects/'+ident+'/document-preview')['statusCode']==200

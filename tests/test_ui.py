# Автоматизированные проверки шаблонов и точности показателей.
"""Проверка нового шаблона, содержимого и точности метрик."""
import re
from html import unescape
from api_autodoc.generator import render_html


def sample_doc():
    return {
        'title':'Demo & <API>', 'description':'Магазин <script>alert(1)</script>', 'version':'1.0.0',
        'generated_at':'2026-11-23T08:00:00+00:00', 'total_requests':6,
        'documented_count':2, 'example_coverage_pct':100.0, 'possibly_truncated':False,
        'sample_limit':3000,
        'endpoints':[
            {'method':'GET','path':'/items','key':'GET /items','summary':'Все товары',
             'description':'Список <items>', 'description_source':'openapi',
             'parameters':[], 'responses':['200','404'], 'response_details':[{'status':'200','description':'OK','body':None}],
             'request_details':None,'count':4,'errors':1,'avg_ms':12.5,'error_pct':25.0,
             'status_counts':{'200':3,'404':1},'has_example':True,'examples':[{'status':200,'request':{},'response':{'name':'Keyboard'}}]},
            {'method':'POST','path':'/items','key':'POST /items','summary':'Добавить товар',
             'description':'Создание', 'description_source':'openapi',
             'parameters':[], 'responses':['201','400'], 'response_details':[{'status':'201','description':'Created','body':None}],
             'request_details':None,'count':2,'errors':1,'avg_ms':17.5,'error_pct':50.0,
             'status_counts':{'201':1,'400':1},'has_example':True,'examples':[{'status':201,'request':{'name':'X'},'response':{'ok':True}}]},
        ]
    }


def test_ui_uses_measured_counts_not_static_mock():
    text = render_html(sample_doc(),'Без ИИ')
    assert 'Статистика использования API' in text and '6</strong> запросов' in text
    assert 'Успешных' in text and '4' in text and 'Ошибок' in text
    assert '33.3%' in text and '66.7%' in text
    assert '200 OK' in text and '404 Not Found' in text
    assert 'endpoint-1' in text and 'endpoint-2' in text
    assert 'data-endpoint-nav' in text and 'filterEndpoints' in text
    assert 'conic-gradient(' not in text and 'linear-gradient(' not in text
    assert 'Фактические HTTP-статусы:' in text and 'aria-label="Статистика API"' in text
    assert 'Текст подготовлен YandexGPT' not in text


def test_ui_escapes_untrusted_spec_text():
    text = render_html(sample_doc(),'Без ИИ')
    assert '<script>alert(1)</script>' not in text
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in text
    assert '<API>' not in text
    assert '&lt;API&gt;' in text


def test_ui_empty_values_have_no_invented_data():
    doc=sample_doc()
    doc['total_requests']=0
    doc['documented_count']=0
    doc['example_coverage_pct']=0
    for ep in doc['endpoints']:
        ep['count']=ep['errors']=0
        ep['avg_ms']=ep['error_pct']=0
        ep['examples']=[]
        ep['status_counts']={}
    text=render_html(doc,'Без ИИ')
    assert '0</strong> запросов' not in text
    assert 'Реальные примеры пока отсутствуют.' in text
    assert 'id="analytics"' not in text and 'class="endpoint-metrics"' not in text
    assert 'conic-gradient(' not in text


def test_desktop_layout_uses_available_width_without_nested_inspector_scroll():
    page = render_html(sample_doc(), 'Без ИИ')
    assert 'grid-template-columns:minmax(0,1fr) 280px' in page
    assert 'max-width:1230px' not in page
    assert 'position:static;max-height:none;overflow:visible' in page


def test_ui_uses_spacing_instead_of_dot_separators():
    doc = sample_doc()
    doc['endpoints'][0]['examples'].append({'status': 404, 'request': {}, 'response': {'error': 'Missing'}})
    doc['endpoints'][1]['request_details'] = {'content_type': 'application/json', 'schema': {'type': 'object'}}
    doc['endpoints'][1]['response_details'][0]['body'] = {'content_type': 'application/json', 'schema': {'type': 'object'}}
    page = unescape(render_html(doc, 'Без ИИ'))
    assert not re.search(r'[\u2014\u2013\u00b7\u2022\u2027\u2219\u22c5\u30fb]', page)
    assert 'gap:6px 24px' in page
    assert 'span+span:before' not in page
    assert 'Успешных (66.7%)' in page
    assert 'Ошибок (33.3%)' in page
    assert '3 (50.0%)' in page
    assert 'Ответ (JSON)' in page and 'Запрос (JSON)' in page
    assert 'Фактический HTTP 404, пример 2' in page
    assert 'Тело запроса (application/json)' in page
    assert 'Ответ 201 (application/json)' in page


def test_ui_v43_scrollbars_and_expansion_controls():
    page = render_html(sample_doc(), 'Без ИИ')
    assert 'scrollbar-color:#779184 #19231f' in page
    assert '.codebox pre::-webkit-scrollbar-track' in page
    assert '<svg class="chevron"' in page
    assert 'transform:rotate(180deg)' in page
    assert '<pre tabindex="0"' in page
    assert '.schema-entry:last-of-type {border-bottom:0' in page
    assert '"Segoe UI", "Noto Sans", Arial, sans-serif' in page
    assert '<footer class="page-footer"><span>API AutoDoc</span>' not in page
    assert 'К началу документации' not in page
    assert '--page-max:1280px' in page
    assert 'aria-current="location"' in page


def test_ui_does_not_repeat_identical_endpoint_description():
    doc = sample_doc()
    doc['endpoints'][0]['description'] = doc['endpoints'][0]['summary']
    page = render_html(doc, 'Без ИИ')
    assert '<p class="ep-description">Все товары</p>' not in page
    assert '<span class="endpoint-summary">Все товары</span>' in page

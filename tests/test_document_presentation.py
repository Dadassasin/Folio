# Автоматизированные проверки представления документации.
"""Внутренние сводные проверки контракта и покрытие не должны попадать в документы."""
from dataclasses import replace

from test_platform import system, call, create, data, log
from api_autodoc.document_presentation import documentation_content
from api_autodoc.platform import artifact_response, generate_project, repo
from api_autodoc.service import dispatch


HTML = ('<main class="article"><section class="section"><h2>Соответствие OpenAPI</h2>'
        '<p class="subtle">Результаты проверок в выборке журналов: 1 записей.</p>'
        '<div class="table-scroll" tabindex="0" role="region" aria-label="Результаты проверки OpenAPI">'
        '<table class="table"><tr><td>Найдены нарушения</td></tr></table></div></section>'
        '<aside id="analytics"><h2>Статистика использования API</h2><hr class="inspector-rule">'
        '<h3 class="inspector-subhead">Покрытие методов запросами</h3>'
        '<div class="coverage"><span>1 из 2 методов</span><strong>50%</strong></div>'
        '<div class="bar-track" aria-label="Покрытие 50%"><div class="bar-fill" style="width:50%"></div></div>'
        '</aside><footer>Документация</footer></main>')
MD = '''# API

## Соответствие OpenAPI

Результаты проверок в выборке журналов: 1 записей.

| Результат | Записей |
| --- | --- |
| Проверено без нарушений | 0 |
| Найдены нарушения | 1 |
| Частичная проверка | 0 |
| Не проверено | 0 |

## Статистика использования API

| Показатель | Значение |
| --- | --- |
| Запросов в выборке | 1 |
| Покрытие методов запросами | 1 из 2 (50%) |

## Схемы данных
'''


def clean(text):
    assert 'Соответствие OpenAPI' not in text
    assert 'Покрытие методов запросами' not in text
    assert 'Статистика использования API' in text


def test_saved_documents_and_activity(system):
    project=create(system); aid=project['api_id']; api='/api/projects/'+aid
    data(call(system,'POST',api+'/logs',log(status_code=503)))
    generate_project(system,aid)
    project=repo(system[1]).get('apis',aid); rid=project['latest_run_id']
    run=repo(system[1]).get('runs',aid,rid)
    for suffix,field,legacy in [('docs','html_key',HTML),('docs.md','markdown_key',MD)]:
        route='/projects/'+aid+'/'+suffix
        old_route='/projects/'+aid+'/runs/'+rid+'/'+suffix
        clean(call(system,'GET',route)['body'])
        system[2].put(run[field],legacy)
        for url in (route,old_route):
            response=call(system,'GET',url)
            assert response['statusCode']==200
            clean(response['body'])
        assert system[2].get(run[field]).decode()==legacy
    stats=data(call(system,'GET',api+'/stats'))
    assert stats['contract_summary']['counts']=={'violation':1}
    assert stats['example_coverage_pct']==50.0
    token=data(call(system,'POST',api+'/share',{'mode':'enable'}))['token']
    public=dispatch('GET','/share/'+aid+'/'+token,deps=system)['body']
    assert 'Соответствие OpenAPI' not in public and 'Покрытие методов запросами' not in public


def test_large_legacy_signed_copy_is_clean_and_original_unchanged(system):
    aid=create(system)['api_id']; key=f'apis/{aid}/runs/old/documentation.html'
    raw=(HTML+'x'*310000).encode();system[2].put(key,raw)
    seen=[]
    system[2].download_url=lambda name,typ: seen.append(name) or 'https://example.invalid/signed'
    cloud=(replace(system[0],db_backend='ydb'),*system[1:])
    answer=artifact_response(cloud,key,'text/html; charset=utf-8')
    assert answer['statusCode']==302 and seen[0]!=key
    clean(system[2].get(seen[0]).decode())
    assert system[2].get(key)==raw
    assert documentation_content(system[2].get(seen[0]),'text/html')==system[2].get(seen[0])



def test_legacy_method_copy_button_removed_without_removing_anchor():
    raw = ('<details id="method-a9dc7009795364fb"><button type="button" class="copy-anchor" '
           'data-copy-anchor="method-a9dc7009795364fb">Копировать ссылку на метод</button>'
           '<a href="#method-a9dc7009795364fb">POST /posts</a></details>').encode()
    clean = documentation_content(raw, 'text/html')
    assert b'data-copy-anchor' not in clean and b'id="method-a9dc7009795364fb"' in clean
    assert b'href="#method-a9dc7009795364fb"' in clean
    assert documentation_content(clean, 'text/html') == clean
    assert documentation_content(raw, 'text/plain') == raw

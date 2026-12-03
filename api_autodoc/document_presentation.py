# Адаптирует представление сохранённых документов, не меняя исходные артефакты.
"""Совместимость представления документов, созданных до разделения аналитики.

Удаляются только сформированные Folio сводные разделы. Исходные схемы, фактические
примеры, описания методов и сохранённые артефакты остаются неизменными.
"""
import re


_CONTRACT_HTML = re.compile(
    r'<section class="section">\s*<h2>Соответствие OpenAPI</h2>\s*'
    r'<p class="subtle">Результаты проверок в выборке журналов:[^<]*</p>\s*'
    r'<div class="table-scroll" tabindex="0" role="region" '
    r'aria-label="Результаты проверки OpenAPI">\s*<table class="table">'
    r'(?:(?!</table>).)*</table>\s*</div>\s*</section>', re.S)
_COVERAGE_HTML = re.compile(
    r'(?:<hr class="inspector-rule">\s*)?'
    r'<h3 class="inspector-subhead">Покрытие методов (?:запросами|реальными примерами)</h3>\s*'
    r'<div class="coverage">[^<]*<span>[^<]*</span><strong>[^<]*</strong></div>\s*'
    r'<div class="bar-track" aria-label="Покрытие [^"]*">'
    r'<div class="bar-fill" style="[^"]*"></div></div>\s*')
# Только точный сформированный элемент управления, не текст или примеры контракта.
_METHOD_COPY_HTML = re.compile(
    r'<button type="button" class="copy-anchor" data-copy-anchor="[a-zA-Z0-9_-]+">'
    r'Копировать ссылку на метод</button>')
_CONTRACT_MD = re.compile(
    r'^## Соответствие OpenAPI\r?\n\r?\n'
    r'Результаты проверок в выборке журналов:[^\r\n]*\r?\n\r?\n'
    r'\| Результат \| Записей \|\r?\n\| --- \| --- \|\r?\n'
    r'(?:\| (?:Проверено без нарушений|Найдены нарушения|Частичная проверка|Не проверено) \| \d+ \|\r?\n){4}\r?\n?', re.M)
_COVERAGE_MD = re.compile(r'^\| Покрытие методов (?:запросами|реальными примерами) \| \d+ из \d+ \([\d.,]+%\) \|\r?\n', re.M)


def documentation_content(content: bytes, content_type: str) -> bytes:
    """Удаляем старую сводную разметку без изменения сохранённого файла."""
    if content_type.startswith('text/html'):
        patterns = (_CONTRACT_HTML, _COVERAGE_HTML, _METHOD_COPY_HTML)
    elif content_type.startswith('text/markdown'):
        patterns = (_CONTRACT_MD, _COVERAGE_MD)
    else:
        return content
    result = content.decode('utf-8')
    if content_type.startswith('text/html'):
        result=result.replace('<a class="context-link" href="#overview">К началу документации</a>','').replace('<div class="nav-group-label">Справочник</div>','')
        if '<div class="ep-columns">' in result and '/* Cloud Fix: historical presentation */' not in result and '</head>' in result:
            result=result.replace('</head>','<style>/* Cloud Fix: historical presentation */ .article ul{list-style:none;padding-inline-start:0}.folio-doc .article .ep-columns{grid-template-columns:minmax(0,1fr)!important}.article td code{white-space:nowrap;word-break:normal;overflow-wrap:normal}</style></head>',1)
    for pattern in patterns:
        result = pattern.sub('', result)
    return result.encode('utf-8')

# Автоматизированные проверки нормализации технического текста.
import sys
from types import SimpleNamespace
from api_autodoc.ai import AIDescriber
from api_autodoc.generator import render_html
from api_autodoc.analyzer import calculate,parse_spec
import json


def test_model_prose_is_cleaned_without_changing_prompt_or_usage(monkeypatch):
    captured={}
    def complete(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=__import__("json").dumps({"api_overview":"", "description":'\u2705 Создать \u2014 задачу \u00b7 вернуть ID', **{k: [] for k in ("parameters", "request_fields", "responses", "response_fields", "example_explanations", "observations")}}, ensure_ascii=False)))],usage=SimpleNamespace(prompt_tokens=10,completion_tokens=5))
    monkeypatch.setitem(sys.modules,'openai',SimpleNamespace(OpenAI=lambda **kw:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))))
    ep={'method':'POST','path':'/tasks','summary':'Создание','responses':['201'],'parameters':[]}
    result=AIDescriber('fake','folder').describe_metered(ep)
    assert result['description']=='Создать: задачу; вернуть ID'
    assert result['input_tokens']==10 and result['output_tokens']==5
    assert json.loads(captured['messages'][1]['content'])['path']=='/tasks'


def test_document_cleans_prose_but_preserves_contract_identifiers_and_examples():
    path='/items/\u2014'
    raw={'openapi':'3.0.3','info':{'title':'Tasks \u2014 API','version':'1'},'paths':{path:{'get':{'summary':'Список \u00b7 задач','responses':{'200':{'description':'Ответ \u2014 JSON'}}}}}}
    doc=calculate(parse_spec(json.dumps(raw)),[])
    doc['endpoints'][0]['examples']=[{'status':200,'request':None,'response':{'value':'literal\u2014value'}}]
    page=render_html(doc,'Без ИИ')
    assert '<h1>Tasks: API</h1>' in page
    assert 'Список; задач' in page and 'Ответ: JSON' in page
    assert path in page and 'literal\u2014value' in page

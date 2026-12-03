# Автоматизированные проверки диалоговых окон.
"""Этап 11: структура диалогов и безопасное начальное состояние."""
from test_platform import system
from test_folio_login import Elements
from api_autodoc.service import dispatch


def test_dialogs_have_common_shell_and_accessible_titles(system):
    e = Elements(dispatch('GET', '/projects/tasks-demo/logs', deps=system)['body']).elements
    for ident,title in [('contextDialog','contextHeading'),('generationDialog','generationHeading'),('deleteDialog','deleteTitle'),('requestDialog','requestTitle')]:
        assert 'folio-dialog' in e[ident]['class'].split()
        assert e[ident]['aria-labelledby']==title
        assert title in e
    assert e['captureBodies']['role']=='switch'
    assert 'disabled' in e['commitDelete']
    assert 'disabled' in e['commitImport']
    assert 'hidden' in e['rotateConfirm']
    assert e['logFile']['accept']=='.json,.jsonl,.csv'
    assert 'hidden' in e['logTextFields']


def test_home_delete_dialog_uses_same_shell(system):
    e=Elements(dispatch('GET','/',deps=system)['body']).elements
    assert e['deleteDialog']['aria-labelledby']=='deleteTitle'
    assert 'folio-dialog' in e['deleteDialog']['class'].split()
    assert 'disabled' in e['commitDelete']
    assert 'contextDialog' not in e


def test_generation_starts_directly_without_financial_controls(system):
    html=dispatch('GET','/projects/tasks-demo',deps=system)['body']
    e=Elements(html).elements
    for ident in ('useAI','useExamples','startGeneration','generationMode','retryEstimate','aiBudget','approveCost','generationRub','generationTokens','generationSpend','generationPricing'):
        assert ident not in e
    assert 'hidden' in e['retryGeneration'] and 'hidden' in e['viewGeneratedDocument']
    assert 'hidden' in e['generationProgressGroup']
    assert 'backToRuns' not in e and 'runDetails' not in e
    assert '/generation/estimate' not in html
    assert 'href="#runs">История генераций' in html
    for text in ('Подтверждаю расходы','Оценка: недоступна RUB','Расходы на ИИ учтены','Тарифы ИИ не настроены'):
        assert text not in html

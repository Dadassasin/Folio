# Автоматизированные проверки интерфейса импорта спецификаций.
"""Регрессионная проверка этапа 3: понятная диагностика ссылок и общий интерфейс импорта."""
import json
from api_autodoc.service import dispatch
from test_platform import system,call,data,spec
from test_folio_login import Elements


def test_missing_reference_diagnostics(system):
    contract=spec('External API')
    contract['components']={'schemas':{'Item':{'$ref':'schemas/item.yaml#/Item'}}}
    result=data(call(system,'POST','/api/spec/validate',{'yaml':json.dumps(contract)}))
    assert result['compatibility']['missing_refs']==['schemas/item.yaml']
    result=data(call(system,'POST','/api/spec/validate',{'yaml':json.dumps(contract),'related_files':{'schemas/item.yaml':'Item: {type: object}'}}))
    assert result['compatibility']['missing_refs']==[]


def test_shared_spec_options_and_help(system):
    for path,origin in [('/connect','specOrigin'),('/projects/tasks-demo','updateOrigin')]:
        e=Elements(dispatch('GET',path,deps=system)['body']).elements
        for key in ('relatedGroup','advancedSpec','addRelated','relatedPaths','rootPath','strictValidation',origin):
            assert key in e
        assert e['addRelated']['type']=='button'
    assert 'Спецификации API' in dispatch('GET','/help/openapi',deps=system)['body']

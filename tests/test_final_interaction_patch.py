# Автоматизированные проверки приватности документов и HTTP-маршрутов.
from dataclasses import replace
from api_autodoc.config import Config
from api_autodoc.platform import generate_project
from api_autodoc.service import dispatch
from test_platform import system,create,call


def test_all_document_versions_private_even_with_old_public_setting(system, monkeypatch):
    monkeypatch.setenv('PUBLIC_DOCUMENTS','true')
    assert Config(yandex_id_enabled=False,access_code_enabled=True).public_documents is False
    deps=(replace(system[0],public_documents=True),*system[1:])
    assert deps[0].public_documents is False
    p=create(deps);run=generate_project(deps,p['api_id']);base='/projects/'+p['api_id']
    paths=[base+'/docs',base+'/docs.md',base+'/openapi',base+'/specs/'+p['active_spec_id']+'/openapi',base+'/runs/'+run['run_id']+'/docs',base+'/runs/'+run['run_id']+'/docs.md']
    for path in paths:
        assert dispatch('GET',path,deps=deps)['statusCode']==401
        response=call(deps,'GET',path)
        assert response['statusCode']==200
        assert 'no-store' in response['headers']['Cache-Control']
    session=dispatch('POST','/api/session',{'token':deps[0].admin_token},deps=deps)
    cookie=session['headers']['Set-Cookie'].split(';')[0]
    for path in paths:
        assert dispatch('GET',path,headers={'Cookie':cookie},deps=deps)['statusCode']==200


def test_legacy_document_routes_private(system):
    from api_autodoc.generator import build_documentation
    build_documentation(system[1],system[2],system[3])
    for platform in (False,True):
        deps=(replace(system[0],platform_enabled=platform),*system[1:])
        for path in ('/docs','/docs.md'):
            assert dispatch('GET',path,deps=deps)['statusCode']==401
            assert call(deps,'GET',path)['statusCode']==200


def test_privacy_warning_removed_and_settings_kept(system):
    p=create(system)
    html=call(system,'GET','/projects/'+p['api_id'])['body']
    assert 'id="publicationPolicy"' not in html
    assert 'Документация доступна по ссылке без входа' not in html
    assert 'Безопасность данных' in html and 'id="generationDocument"' in html
    assert 'id="dismissGeneration"' in html

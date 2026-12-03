# Управляет публикацией документации и безопасным представлением для читателей.
"""Формируем публичную документацию из контракта и сохранённых пояснений без закрытых журналов."""
import json
from .analyzer import parse_spec, calculate, utcnow
from .generator import render_html
from .project_access import APIError
from .secret_guard import credentials, contains
from .publication_safety import public_contract, _restore_editorial


def render_public(cfg, files, metadata, run):
    # Публичное представление строим на очищенном контракте без журналов.
    raw_spec=parse_spec(files.get(metadata['object_key']),metadata.get('source_url',''))
    spec=public_contract(raw_spec)
    doc=calculate(spec,[])
    if run.get('_portable_key'):
        from .portable_openapi import restore_document
        layer=json.loads(files.get(run['_portable_key']))
        doc=restore_document(spec,layer,public=True,raw_spec=raw_spec,cfg=cfg)
    if not run.get('_portable_key'):doc['generated_at']=run.get('finished_at') or run.get('created_at') or utcnow()
    doc['public_view']=True
    _restore_editorial(cfg,files,doc,raw_spec,run)
    html=render_html(doc,'YandexGPT' if any(ep.get('description_source')=='yandexgpt' for ep in doc['endpoints']) else 'OpenAPI')
    if contains(html,credentials(cfg)):raise APIError(409,'Документация содержит служебный секрет')
    # Оставляем запас до общего ограничения размера ответа Gateway.
    if cfg.db_backend=='ydb' and len(html.encode('utf8'))>1000000:raise APIError(413,'Документация слишком велика для публичного просмотра')
    return html

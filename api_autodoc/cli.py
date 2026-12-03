# Реализует команды локального запуска, подготовки данных и обслуживания сервиса.
"""CLI: bootstrap, demo, generate, serve, export. Без скрытых внешних действий."""
import argparse
import json
from pathlib import Path
from .config import ROOT
from .analyzer import parse_spec,utcnow
from .service import dependencies,dispatch


def bootstrap():
    cfg,store,artifacts,_=dependencies()
    if cfg.db_backend=='ydb':
        store.init_schema(ROOT/'infrastructure'/'schema.yql')
    store.seed()
    raw=(ROOT/'api'/'products.yaml').read_bytes()
    spec=parse_spec(raw)
    try:
        artifacts.get('openapi/products.yaml')
    except (FileNotFoundError,KeyError):
        artifacts.put('openapi/products.yaml',raw,'application/yaml; charset=utf-8')
        store.add_spec({'spec_id':'products-demo','version':spec['version'],
                    'author':'Учебный проект','created_at':utcnow(),
                        'object_key':'openapi/products.yaml'})
    if cfg.platform_enabled:
        from .migration import migrate
        migrate(dependencies(),apply=True)
    print('Созданы данные каталога и загружена OpenAPI-спецификация.')


def main():
    parser=argparse.ArgumentParser(description='API AutoDoc, учебный проект №29')
    parser.add_argument('command',choices=['bootstrap','demo','generate','serve','stats','recover-jobs'])
    args=parser.parse_args()
    if args.command=='bootstrap':
        bootstrap()
    elif args.command=='serve':
        from .local_server import main as serve
        serve()
    elif args.command=='demo':
        requests=[('GET','/products',None),('GET','/products/12',None),
                  ('GET','/products/missing',None),('POST','/products',{'name':'Monitor','price':19900}),
                  ('POST','/products',{'name':'','price':-5}),('DELETE','/products/missing',None)]
        for method,path,data in requests:
            result=dispatch(method,path,data)
            print(method,path,result['statusCode'])
    elif args.command=='generate':
        cfg,_,_,_=dependencies()
        result=dispatch('POST','/generate',headers={'X-Admin-Token':cfg.admin_token})
        print(json.dumps(json.loads(result['body']),ensure_ascii=False,indent=2))
    elif args.command=='recover-jobs':
        from .job_dispatch import recover_pending
        print(json.dumps(recover_pending(dependencies(),queued_after=0,retry_failed_dispatch=True),ensure_ascii=False))
    elif args.command=='stats':
        result=dispatch('GET','/stats')
        print(json.dumps(json.loads(result['body']),ensure_ascii=False,indent=2))

if __name__=='__main__': main()

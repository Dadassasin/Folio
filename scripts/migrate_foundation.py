# Запускает миграцию базовой структуры платформы.
"""Дополняющее обновление схемы. Перед применением остановите экземпляры приложения."""
import argparse
import os
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--apply',action='store_true');p.add_argument('--env-file',type=Path);args=p.parse_args()
    if args.env_file:
        if not args.env_file.is_file():p.error('Environment file not found')
        os.environ['FOLIO_ENV_FILE']=str(args.env_file.resolve())
        from dotenv import load_dotenv
        load_dotenv(args.env_file,override=True)
    from api_autodoc.config import Config
    cfg=Config();cfg.validate()
    if not args.apply:
        print(json.dumps({'mode':'dry-run','backend':cfg.db_backend,'migration':'002-server-auth','changes':'Add autodoc_auth table and migration records. No project data rewritten.'},indent=2));return
    if cfg.db_backend=='sqlite':
        path=Path(cfg.sqlite_path)
        if path.exists():
            backup=path.with_name(path.name+'.before-foundation-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.bak')
            with sqlite3.connect(path) as src,sqlite3.connect(backup) as dst:src.backup(dst)
            print('SQLite backup:',backup)
    from api_autodoc.service import dependencies
    from api_autodoc.platform import repo
    repository=repo(dependencies()[1]);repository.initialize()
    print(json.dumps({'mode':'apply','migrations':repository.list('auth','migrations'),'status':'verified'},indent=2))

if __name__=='__main__':main()

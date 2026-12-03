# Запускает перенос проектов в обновлённую структуру.
"""По умолчанию пробный запуск. --apply выполняет дополняющую миграцию с сохранением старых данных."""
import argparse
import os
import json
import sqlite3
from datetime import datetime,timezone
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--env-file',type=Path)
    args=parser.parse_args()
    if args.env_file:
        if not args.env_file.is_file():parser.error('Environment file not found')
        os.environ['FOLIO_ENV_FILE']=str(args.env_file.resolve())
        from dotenv import load_dotenv
        load_dotenv(args.env_file,override=True)
    from api_autodoc.service import dependencies
    from api_autodoc.migration import migrate
    deps=dependencies()
    if args.apply and deps[0].db_backend=='sqlite':
        path=Path(deps[0].sqlite_path)
        backup=path.with_name(path.name+'.before-projects-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.bak')
        with sqlite3.connect(path) as source, sqlite3.connect(backup) as target: source.backup(target)
        print('SQLite backup:',backup)
    print(json.dumps(migrate(deps,args.apply),ensure_ascii=False,indent=2))


if __name__=='__main__': main()

# Выгружает данные аналитики в CSV.
"""Экспорт локальных агрегатов в CSV. Облачный DataLens подключается к YDB напрямую."""
import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api_autodoc.service import dependencies

_,store,_,_=dependencies()
rows=store.list_stats()
if not rows:
    raise SystemExit('Нет статистики: выполните generate')
columns=['method','route','calls','errors','avg_duration_ms','has_example','last_updated']
path=Path('examples')/'endpoint_stats.csv'
path.parent.mkdir(exist_ok=True)
with path.open('w',newline='',encoding='utf-8-sig') as out:
    writer=csv.DictWriter(out,fieldnames=columns)
    writer.writeheader()
    writer.writerows({k:row[k] for k in columns} for row in rows)
print(path)

# Обновляет демонстрационные материалы.
"""Повторная генерация примеров из фактических демонстрационных операций во временной изолированной БД."""
import csv
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))


def main():
    from api_autodoc.config import Config
    from api_autodoc.stores import SQLiteStore
    from api_autodoc.artifacts import LocalArtifacts
    from api_autodoc.ai import AIDescriber
    from api_autodoc.service import dispatch
    from api_autodoc.generator import build_documentation
    with tempfile.TemporaryDirectory() as directory:
        folder=Path(directory)
        db=SQLiteStore(folder/'demo.db')
        db.seed()
        files=LocalArtifacts(folder/'objects')
        files.put('openapi/products.yaml',(ROOT/'api/products.yaml').read_bytes())
        deps=Config(),db,files,AIDescriber()
        requests=[('GET','/products',None),('GET','/products/12',None),
                  ('GET','/products/missing',None),
                  ('POST','/products',{'name':'Monitor','price':19900}),
                  ('POST','/products',{'name':'','price':-5}),
                  ('DELETE','/products/25',None),('DELETE','/products/missing',None)]
        for method,path,body in requests:
            dispatch(method,path,body,deps=deps)
        result=build_documentation(db,files,AIDescriber())
        output=ROOT/'examples'
        output.mkdir(exist_ok=True)
        for extension in ('html','md'):
            (output/f'documentation.{extension}').write_bytes(files.get(f'generated/latest.{extension}'))
        columns=['method','route','calls','errors','avg_duration_ms','has_example','last_updated']
        with (output/'endpoint_stats.csv').open('w',encoding='utf-8-sig',newline='') as out:
            writer=csv.DictWriter(out,fieldnames=columns,extrasaction='ignore')
            writer.writeheader()
            writer.writerows(db.list_stats())
        print('Refreshed HTML, Markdown, CSV from',result['requests'],'recorded demo operations; AI off.')


if __name__=='__main__':
    main()

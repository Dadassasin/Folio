# Выполняет базовую проверку HTTP-интерфейса.
"""Проверка инициализированного демонстрационного API через HTTP локально или через API Gateway.

Создаёт и удаляет один временный товар, генерирует документацию. Токен считывается
из ADMIN_TOKEN, не из аргумента командной строки или выведенного тела ответа.
"""
import argparse
import json
import os
import urllib.error
import urllib.request


def smoke(base_url, token):
    def request(method, path, expected, payload=None, admin=False):
        headers={'Content-Type':'application/json'}
        if admin:
            headers['X-Admin-Token']=token
        data=json.dumps(payload).encode() if payload is not None else None
        req=urllib.request.Request(base_url.rstrip('/')+path, data=data, headers=headers, method=method)
        try:
            response=urllib.request.urlopen(req, timeout=240)
        except urllib.error.HTTPError as exc:
            response=exc
        with response:
            status=response.code
            body=response.read()
        if status != expected:
            raise RuntimeError(f'{method} {path}: expected {expected}, received {status}')
        print(f'PASS {method} {path}: {status}')
        return body

    request('GET','/health',200)
    request('GET','/products',200)
    request('GET','/products/autodoc-smoke-missing',404)
    request('POST','/products',400,{'name':'','price':-1})
    created=json.loads(request('POST','/products',201,{'name':'AutoDoc smoke temporary product','price':1}))
    try:
        request('GET','/products/'+created['id'],200)
    finally:
        request('DELETE','/products/'+created['id'],204)
    request('POST','/generate',403)
    result=json.loads(request('POST','/generate',200,admin=True))
    request('GET','/docs',401)
    request('GET','/docs',200,admin=True)
    request('GET','/docs.md',401)
    request('GET','/docs.md',200,admin=True)
    stats=json.loads(request('GET','/stats',200))['endpoints']
    assert len(stats)==4, 'Smoke requires the demo products OpenAPI'
    assert sum(row['calls'] for row in stats)==result['requests']
    print('PASS: generated statistics match GET /stats; AI mode:',result['ai_mode'])
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url',required=True)
    parser.add_argument('--require-ai',action='store_true',help='Fail unless all endpoint descriptions came from YandexGPT')
    args=parser.parse_args()
    token=os.getenv('ADMIN_TOKEN')
    if not token:
        parser.error('Set ADMIN_TOKEN in the environment')
    result=smoke(args.base_url,token)
    if args.require_ai and (result['ai_mode']!='yandexgpt' or result.get('ai_failures')):
        raise SystemExit('FAIL: real YandexGPT descriptions were not produced for every endpoint')

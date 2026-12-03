# Формирует стандартную структуру HTTP-ответов сервиса.
"""Общий формат HTTP-ответа JSON для транспортных адаптеров."""
import json

def respond(status,body,headers=None):
    return {'statusCode':status,'headers':{'Content-Type':'application/json; charset=utf-8',
                   'Cache-Control':'no-store',**(headers or {})},
            'isBase64Encoded':False,'body':json.dumps(body,ensure_ascii=False)}

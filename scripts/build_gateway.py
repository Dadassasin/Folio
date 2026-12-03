# Формирует конфигурацию API Gateway.
"""Генерирует инфраструктурный OpenAPI с конкретными ID, без облачных вызовов."""
import argparse
import re
from pathlib import Path

root=Path(__file__).resolve().parent.parent

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--api-function-id',required=True)
    p.add_argument('--generator-function-id',required=True)
    p.add_argument('--gateway-service-account-id',required=True)
    p.add_argument('--bucket',required=True)
    args=p.parse_args()
    values={'__API_FUNCTION_ID__':args.api_function_id,
            '__GEN_FUNCTION_ID__':args.generator_function_id,
            '__GATEWAY_SA_ID__':args.gateway_service_account_id,
            '__BUCKET__':args.bucket}
    text=(root/'infrastructure'/'gateway.template.yaml').read_text(encoding='utf-8')
    for k,v in values.items():
        if not v or (k!='__BUCKET__' and not re.fullmatch(r'[a-z0-9]{10,64}',v)) or (k=='__BUCKET__' and not re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]',v)):
            raise ValueError('Недопустимое значение: '+k)
        text=text.replace(k,v)
    dest=root/'infrastructure'/'gateway.generated.yaml'
    dest.write_text(text,encoding='utf-8')
    print(dest)

if __name__=='__main__':main()

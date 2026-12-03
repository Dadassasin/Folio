# Проверяет доступность настроенных облачных подключений.
"""Проверка YDB и Object Storage только на чтение с явным окружением обслуживания.
Не создаёт таблицы, не вызывает YandexGPT и не выводит учётные данные, объекты или строки.
"""
import argparse
from pathlib import Path
from cloud_common import select_env, validate_cloud


def check_database(store):
    from api_autodoc.project_store import TABLES
    store._run('SELECT 1 AS ready;')
    for name in TABLES:
        store._run(f'SELECT api_id FROM autodoc_{name} LIMIT 1;')
    migrations = store._run("SELECT id FROM autodoc_auth WHERE api_id = 'migrations';")
    if not {'001-project-store','002-server-auth'} <= {row['id'] for row in migrations}:
        raise RuntimeError('Foundation migrations are not applied')


def check_storage(files):
    # HEAD подтверждает доступ к бакету, а не приватность каждого объекта.
    files.s3.head_bucket(Bucket=files.bucket)
    # Читаем только конфигурацию доступа; не выводим ACL бакета или имена объектов.
    acl=files.s3.get_bucket_acl(Bucket=files.bucket)
    for grant in acl.get('Grants', []):
        if grant.get('Grantee', {}).get('URI', '').rsplit('/',1)[-1] in ('AllUsers','AuthenticatedUsers'):
            raise RuntimeError('Bucket has a broad ACL grant')
    result=files.s3.list_objects_v2(Bucket=files.bucket, MaxKeys=1)
    if result.get('Contents'):
        files.s3.head_object(Bucket=files.bucket, Key=result['Contents'][0]['Key'])


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--env-file', type=Path, required=True);a=p.parse_args()
    select_env(a.env_file)
    from api_autodoc.config import Config
    from api_autodoc.secret_guard import quiet_sdk_logs
    from api_autodoc.stores import YDBStore
    from api_autodoc.artifacts import S3Artifacts
    cfg=Config();validate_cloud(cfg);quiet_sdk_logs()
    if cfg.ydb_auth != 'env': raise ValueError('Local maintenance requires YDB_AUTH=env')
    store=YDBStore(cfg.ydb_endpoint,cfg.ydb_database,cfg.ydb_auth)
    try:
        check_database(store);print('PASS: YDB platform tables and migrations')
        check_storage(S3Artifacts(cfg.s3_bucket,cfg.s3_endpoint));print('PASS: Object Storage bucket, listing, ACL check')
    finally:
        store.pool.stop();store.driver.stop()
    print('NOT VERIFIED: runtime service account, bucket policy, object ACLs, write permissions, YandexGPT, Gateway')


if __name__=='__main__':
    try: main()
    except Exception as exc: raise SystemExit('FAIL: '+type(exc).__name__+'; check maintenance credentials, schema and IAM') from None

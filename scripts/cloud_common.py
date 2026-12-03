# Общие вспомогательные функции облачных сценариев.
"""Общая явная облачная конфигурация без сетевых вызовов и вывода секретов."""
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def select_env(path):
    if path is not None:
        path = Path(path).resolve()
        if not path.is_file():
            raise ValueError('Environment file does not exist')
        # Выбираем файл до импорта Config; не дополняем его данными из .env.
        os.environ['FOLIO_ENV_FILE'] = str(path)
        from dotenv import load_dotenv
        load_dotenv(path, override=True)


def origin(value):
    u = urlsplit(value)
    if (u.scheme != 'https' or not u.hostname or u.username or u.password
            or u.query or u.fragment or u.path not in ('', '/') or u.port not in (None, 443)
            or 'replace' in value.lower() or any(c.isspace() for c in value)):
        raise ValueError('Use the actual HTTPS gateway origin, without path or credentials')
    return value.rstrip('/')


def validate_cloud(cfg):
    cfg.validate()
    if cfg.db_backend != 'ydb' or cfg.storage_backend != 's3' or not cfg.platform_enabled:
        raise ValueError('Set DB_BACKEND=ydb, STORAGE_BACKEND=s3, PLATFORM_ENABLED=true')
    if cfg.proxy_local_port:
        raise ValueError('PROXY_LOCAL_PORT must be disabled in cloud')
    if not re.fullmatch(r'[a-z0-9]{10,64}', cfg.generator_function_id):
        raise ValueError('Set GENERATOR_FUNCTION_ID')
    base = origin(cfg.platform_base_url)
    if cfg.yandex_id_enabled and cfg.yandex_id_redirect_uri != base + '/auth/yandex/callback':
        raise ValueError('OAuth redirect URI must match the gateway origin')
    required = {'YDB_ENDPOINT': cfg.ydb_endpoint, 'YDB_DATABASE': cfg.ydb_database,
                'S3_BUCKET': cfg.s3_bucket, 'ADMIN_TOKEN': cfg.admin_token,
                'YANDEX_FOLDER_ID': cfg.ai_folder_id, 'YANDEX_API_KEY': cfg.ai_api_key,
                'FOLIO_SESSION_SECRET': cfg.session_secret,
                'AWS_ACCESS_KEY_ID': os.getenv('AWS_ACCESS_KEY_ID', ''),
                'AWS_SECRET_ACCESS_KEY': os.getenv('AWS_SECRET_ACCESS_KEY', '')}
    if cfg.yandex_id_enabled:
        required.update(YANDEX_ID_CLIENT_ID=cfg.yandex_id_client_id,
                        YANDEX_ID_CLIENT_SECRET=cfg.yandex_id_client_secret)
    missing = [k for k, v in required.items() if not v or 'REPLACE' in v.upper() or v.startswith('YOUR_')]
    if missing:
        raise ValueError('Missing or placeholder configuration: ' + ', '.join(missing))
    if len(cfg.session_secret) < 32 or cfg.session_secret == cfg.admin_token:
        raise ValueError('Use a separate FOLIO_SESSION_SECRET of at least 32 characters')
    endpoint = urlsplit(cfg.ydb_endpoint)
    if endpoint.scheme != 'grpcs' or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise ValueError('YDB endpoint must be grpcs without credentials')
    if cfg.s3_endpoint.rstrip('/') != 'https://storage.yandexcloud.net':
        raise ValueError('Cloud check requires the official Yandex Object Storage HTTPS endpoint')
    return base

# Считывает переменные окружения, задаёт настройки и проверяет их корректность.
"""Конфигурация. Локальный режим по умолчанию, облачные креды только через ENV."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(Path(os.environ.get('FOLIO_ENV_FILE', str(ROOT / '.env'))))


@dataclass(frozen=True)
class Config:
    # Явная подмена тестовых данных только через Python, не считывается из окружения.
    allow_offline_generation: bool = False
    platform_enabled: bool | None = None
    proxy_enabled: bool | None = None
    proxy_local_port: int = int(os.getenv("PROXY_LOCAL_PORT", "0"))
    public_documents: bool | None = None
    db_backend: str = os.getenv('DB_BACKEND', 'sqlite')
    storage_backend: str = os.getenv('STORAGE_BACKEND', 'local')
    sqlite_path: str = os.getenv('SQLITE_PATH', str(ROOT / 'data' / 'demo.sqlite'))
    artifacts_dir: str = os.getenv('ARTIFACTS_DIR', str(ROOT / 'data' / 'artifacts'))
    ydb_endpoint: str = os.getenv('YDB_ENDPOINT', '')
    ydb_database: str = os.getenv('YDB_DATABASE', '')
    ydb_auth: str = os.getenv('YDB_AUTH', 'env')
    s3_bucket: str = os.getenv('S3_BUCKET', '')
    s3_endpoint: str = os.getenv('S3_ENDPOINT', 'https://storage.yandexcloud.net')
    yandex_id_enabled: bool = os.getenv('YANDEX_ID_ENABLED','false').lower()=='true'
    yandex_id_client_id: str = os.getenv('YANDEX_ID_CLIENT_ID','')
    yandex_id_client_secret: str = field(default=os.getenv('YANDEX_ID_CLIENT_SECRET',''), repr=False)
    yandex_id_redirect_uri: str = os.getenv('YANDEX_ID_REDIRECT_URI','http://127.0.0.1:8000/auth/yandex/callback')
    access_code_enabled: bool = os.getenv('ACCESS_CODE_ENABLED','true').lower()=='true'
    session_secret: str = field(default=os.getenv('FOLIO_SESSION_SECRET',''), repr=False)
    ai_api_key: str = field(default=os.getenv('YANDEX_API_KEY', ''), repr=False)
    ai_folder_id: str = os.getenv('YANDEX_FOLDER_ID', '')
    ai_model: str = os.getenv('YANDEX_MODEL', 'yandexgpt-5.1')
    ai_connect_timeout: int = int(os.getenv('AI_CONNECT_TIMEOUT','15'))
    ai_read_timeout: int = int(os.getenv('AI_READ_TIMEOUT','40'))
    admin_token: str = field(default=os.getenv('ADMIN_TOKEN', 'local-only-token'), repr=False)
    generator_function_id: str = os.getenv('GENERATOR_FUNCTION_ID','')
    platform_base_url: str = os.getenv('PLATFORM_BASE_URL','')
    datalens_dashboard_url: str = os.getenv('DATALENS_DASHBOARD_URL','')
    ai_max_job_tokens: int = int(os.getenv('AI_MAX_JOB_TOKENS','5000000'))
    ai_input_rub_per_million: str = os.getenv('AI_INPUT_RUB_PER_MILLION','0')
    ai_output_rub_per_million: str = os.getenv('AI_OUTPUT_RUB_PER_MILLION','0')
    generation_chunk_methods: int = int(os.getenv('GENERATION_CHUNK_METHODS','3'))
    generation_chunk_seconds: int = int(os.getenv('GENERATION_CHUNK_SECONDS','75'))

    def __post_init__(self):
        if self.proxy_enabled is None:
            value=os.getenv('PROXY_ENABLED')
            object.__setattr__(self,'proxy_enabled',value.lower()=='true' if value is not None else self.db_backend=='sqlite' and self.storage_backend=='local')
        # Сохраняем прежнее поле конструктора для совместимости, но не открываем документы публично.
        object.__setattr__(self,'public_documents',False)
        if self.platform_enabled is None:
            enabled=os.getenv('PLATFORM_ENABLED','true' if self.db_backend=='sqlite' else 'false').lower()=='true'
            object.__setattr__(self,'platform_enabled',enabled)

    # Консервативные лимиты учебного сервиса; ноль отключает ограничение.
    max_projects_per_account: int = int(os.getenv("FOLIO_MAX_PROJECTS", "50"))
    max_logs_per_project: int = int(os.getenv("FOLIO_MAX_LOGS", "50000"))
    max_daily_ai_tokens: int = int(os.getenv("FOLIO_DAILY_AI_TOKENS", "5000000"))

    proxy_requests_per_minute: int = int(os.getenv("FOLIO_PROXY_REQUESTS_PER_MINUTE", "120"))
    max_global_daily_ai_tokens: int = int(os.getenv("FOLIO_GLOBAL_DAILY_AI_TOKENS", "10000000"))

    def validate(self):
        if min(self.max_projects_per_account,self.max_logs_per_project,self.max_daily_ai_tokens,self.max_global_daily_ai_tokens,self.proxy_requests_per_minute)<0:
            raise ValueError("Лимиты Folio должны быть неотрицательными")
        if not self.access_code_enabled and not self.yandex_id_enabled:
            raise ValueError('Включите хотя бы один способ входа')
        if self.yandex_id_enabled:
            from urllib.parse import urlsplit
            if not self.yandex_id_client_id or not self.yandex_id_client_secret:
                raise ValueError('Укажите YANDEX_ID_CLIENT_ID и YANDEX_ID_CLIENT_SECRET')
            if len(self.session_secret)<32 or self.session_secret==self.admin_token:
                raise ValueError('FOLIO_SESSION_SECRET: отдельный случайный ключ не короче 32 символов')
            if len(self.admin_token)<16 or self.admin_token in {'local-only-token','change-this-before-cloud'}:
                raise ValueError('Для Яндекс ID задайте собственный случайный ADMIN_TOKEN (не менее 16 символов)')
            callback=urlsplit(self.yandex_id_redirect_uri)
            loopback=callback.hostname in ('localhost','127.0.0.1','::1')
            if (not callback.hostname or callback.username or callback.password or callback.query or callback.fragment
                or callback.path!='/auth/yandex/callback' or not (callback.scheme=='https' or (callback.scheme=='http' and loopback))
                or (self.db_backend=='ydb' and callback.scheme!='https')):
                raise ValueError('YANDEX_ID_REDIRECT_URI: HTTPS или локальный HTTP, путь /auth/yandex/callback')

        if self.datalens_dashboard_url:
            from urllib.parse import urlsplit
            dashboard=urlsplit(self.datalens_dashboard_url)
            if dashboard.scheme!='https' or not dashboard.hostname or dashboard.username or dashboard.password:
                raise ValueError('DATALENS_DASHBOARD_URL: HTTPS ссылка на дашборд без учётных данных')
        if self.platform_base_url:
            from urllib.parse import urlsplit
            base=urlsplit(self.platform_base_url)
            if base.scheme not in ('http','https') or not base.hostname or base.username or base.password or base.query or base.fragment:
                raise ValueError('PLATFORM_BASE_URL: HTTP(S) адрес платформы без секретов и query')
        if not 3<=self.ai_connect_timeout<=30 or not 10<=self.ai_read_timeout<=60:
            raise ValueError('AI_CONNECT_TIMEOUT: 3-30; AI_READ_TIMEOUT: 10-60 секунд')
        from decimal import Decimal,InvalidOperation
        if self.ai_max_job_tokens<1 or not 1<=self.generation_chunk_methods<=10 or not 25<=self.generation_chunk_seconds<=90:
            raise ValueError('Проверьте лимиты генерации: токены >0, порция 1-10, время 25-90 секунд')
        for rate in (self.ai_input_rub_per_million,self.ai_output_rub_per_million):
            try:
                value=Decimal(rate)
                if not value.is_finite() or value<0:raise ValueError()
            except (InvalidOperation,ValueError):raise ValueError('Тариф ИИ должен быть конечным неотрицательным числом')
        if self.db_backend not in {'sqlite', 'ydb'}:
            raise ValueError('DB_BACKEND: sqlite или ydb')
        if self.storage_backend not in {'local', 's3'}:
            raise ValueError('STORAGE_BACKEND: local или s3')
        if self.ydb_auth not in {'env', 'metadata'}:
            raise ValueError('YDB_AUTH: env или metadata')
        if self.db_backend == 'ydb' and not (self.ydb_endpoint and self.ydb_database):
            raise ValueError('Задайте YDB_ENDPOINT и YDB_DATABASE')
        if self.storage_backend == 's3' and not self.s3_bucket:
            raise ValueError('Задайте S3_BUCKET')
        if (self.db_backend == 'ydb' or self.storage_backend == 's3') and (self.admin_token in {'local-only-token', 'change-this-before-cloud'} or len(self.admin_token) < 16):
            raise ValueError('Для облака задайте собственный ADMIN_TOKEN')
        if bool(self.ai_api_key) != bool(self.ai_folder_id):
            raise ValueError('YANDEX_API_KEY и YANDEX_FOLDER_ID задаются вместе')

        if self.ai_api_key and (len(self.ai_api_key)<2 or any(c.isspace() for c in self.ai_api_key)):
            raise ValueError('YANDEX_API_KEY: укажите полный секретный API-ключ без пробелов')
        if self.ai_folder_id and any(c.isspace() for c in self.ai_folder_id):
            raise ValueError('YANDEX_FOLDER_ID: укажите идентификатор каталога без пробелов')

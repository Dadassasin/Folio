# Удаляет проект и связанные данные с учётом ограничений безопасности.
"""Удаление проекта с ограничением области и безопасными повторами, постоянная блокировка записи объектов."""
from .dependencies import as_dependencies
import secrets
import time
from contextlib import contextmanager
from .analyzer import utcnow

# Дольше настроенного времени выполнения Cloud Functions. Сбой пишущего обработчика временно
# блокирует удаление, чтобы не допустить позднюю запись во время очистки.
WRITE_LEASE_SECONDS = 600


def active(tx, api_id):
    from .project_access import APIError
    p = tx.get('apis', api_id)
    if not p or p.get('status') != 'active':
        raise APIError(409, 'API недоступен или удаляется')
    return p


@contextmanager
def object_writer(deps, api_id):
    deps = as_dependencies(deps)
    from .project_access import repo
    repository = repo(deps.store); token = secrets.token_hex(16)
    def acquire(tx):
        p = active(tx, api_id)
        now = time.time()
        leases = {k:v for k,v in p.get('_writers', {}).items() if v > now}
        leases[token] = now + WRITE_LEASE_SECONDS
        p['_writers'] = leases
        tx.put('apis', api_id, p)
    repository.transaction(acquire)
    try:
        yield
    finally:
        def release(tx):
            p = tx.get('apis', api_id)
            if p and token in p.get('_writers', {}):
                p['_writers'].pop(token)
                tx.put('apis', api_id, p)
        repository.transaction(release)


def put_object(deps, api_id, key, data, content_type):
    deps = as_dependencies(deps)
    if not key.startswith(f'apis/{api_id}/'):
        raise ValueError('Объект вне проекта')
    from .secret_guard import credentials, reject
    reject(data,credentials(deps.config))
    with object_writer(deps, api_id):
        deps.artifacts.put(key, data, content_type)


def delete_project(deps, api_id, confirmation, owner_id="legacy"):
    deps = as_dependencies(deps)
    from .project_access import repo, APIError, require_id, require_owner
    require_id(api_id)
    repository = repo(deps.store)
    def mark(tx):
        p = tx.get('apis', api_id)
        if not p: raise APIError(404, 'API не найден')
        require_owner(p,owner_id)
        if p.get('status') == 'deleted': return False
        if not isinstance(confirmation, str) or confirmation != p['name']:
            raise APIError(400, 'Введите точное название API')
        if p.get('active_job_id') or p.get('generation_until', 0) > time.time():
            raise APIError(409, 'Завершите или отмените генерацию перед удалением')
        if any(v > time.time() for v in p.get('_writers', {}).values()):
            raise APIError(409, 'Сейчас сохраняются данные API. Повторите удаление позже')
        p.update(status='deleting', updated_at=utcnow())
        tx.put('apis', api_id, p)
        return True
    if not repository.transaction(mark):
        return {'api_id':api_id, 'status':'deleted'}
    # Блокируем все операции чтения и записи до работы с хранилищем. При сбое
    # сохраняем состояние удаления, чтобы администратор мог безопасно повторить операцию.
    try:
        deps.artifacts.delete_prefix(f'apis/{api_id}/')
        for table in ('logs','stats','runs','specs'):
            repository.transaction(lambda tx,t=table: tx.clear(t,api_id))
        def finish(tx):
            tx.put('apis',api_id,{'api_id':api_id,'status':'deleted','deleted_at':utcnow(),**({'owner_id':owner_id} if owner_id!='legacy' else {})})
        repository.transaction(finish)
    except Exception as exc:
        import logging
        logging.error('Project cleanup failed (%s)', type(exc).__name__)
        raise APIError(503,'Удаление не завершено. Доступ закрыт. Повторите удаление.') from None
    return {'api_id':api_id, 'status':'deleted'}


def discard_uncommitted(deps, key):
    """Очистка уникального объекта по возможности после однозначного отказа."""
    deps = as_dependencies(deps)
    import logging
    try:
        deps.artifacts.delete(key)
    except Exception as exc:
        logging.warning('Uncommitted object cleanup failed (%s)', type(exc).__name__)

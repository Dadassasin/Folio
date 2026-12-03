# Отбирает безопасные данные для примеров и контекста модели.
"""Примеры с ограничениями и списком разрешённых полей для журналов и языковой модели."""


def safe_log_body(obj, depth=0):
    if depth >= 8:
        return None
    if isinstance(obj, list):
        return [safe_log_body(v, depth + 1) for v in obj[:10]]
    if isinstance(obj, dict):
        return {k: safe_log_body(v, depth + 1) for k, v in obj.items()
                if k in ('id', 'name', 'price', 'error')}
    if isinstance(obj, str):
        from .body_policy import sensitive_value
        return "[REDACTED]" if sensitive_value(obj) else obj[:1000]
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return None

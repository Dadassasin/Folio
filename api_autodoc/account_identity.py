# Проверяет идентификаторы аккаунтов и очищает отображаемые данные профиля.
"""Проверка идентичности аккаунта и значения профиля только для отображения."""
import re
OWNER = re.compile(r'yandex-[a-f0-9]{64}\Z')

def profile_label(value, limit=120):
    # Только отображаемые данные, не утверждения об авторизации. Удаляем управляющие и двунаправленные метки.
    import unicodedata
    if not isinstance(value,str):return ''
    return ' '.join(''.join(c for c in value if not unicodedata.category(c).startswith('C')).split())[:limit]


def display_profile(profile):
    profile=profile if isinstance(profile,dict) else {}
    return {'name':profile_label(profile.get('name')), 'login':profile_label(profile.get('login'),80)}

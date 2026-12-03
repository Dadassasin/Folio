# Формирует страницы приложения из шаблонов Jinja2.
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, select_autoescape


def render_platform(path, session_verified=False, yandex_id_enabled=False, access_code_enabled=True, initial_profile=None, degraded=False):
    parts=path.strip('/').split('/')
    api_id=parts[1] if parts[0]=='projects' and len(parts)>1 else ''
    view=parts[2] if len(parts)>2 else 'overview'
    env=Environment(loader=FileSystemLoader(str(Path(__file__).resolve().parent.parent/'templates')),
                    autoescape=select_autoescape(['html']))
    return env.get_template('platform.html').render(api_id=api_id,view=view,degraded=degraded,connect=path=='/connect',session_verified=session_verified,initial_profile=initial_profile,yandex_id_enabled=yandex_id_enabled,access_code_enabled=access_code_enabled,login_page=path=='/login',help_page=parts[1] if parts[0]=='help' and len(parts)>1 else '')

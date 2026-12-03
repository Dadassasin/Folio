# Собирает статические HTML-страницы для Object Storage.
"""Сборка только публичных оболочек интерфейса и необязательного Gateway к Object Storage на том же источнике.
Без SDK, учётных данных, базы и сетевых вызовов; пользовательские данные не публикуются.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import yaml
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from api_autodoc.platform_ui import render_platform
from api_autodoc.error_pages import error_page

PAGES={'/':'home','/login':'login','/connect':'connect','/help':'help-start',**{'/help/'+x:'help-'+x for x in ('start','integration','import','openapi','privacy','generation','activity','troubleshooting')}}
PROJECT_VIEWS=('overview','logs','import','runs','integration','settings','spec')
PROJECT_ID='folio-static-project-placeholder'
PROJECT_ROUTES={'/projects/{api_id}':'overview',**{'/projects/{api_id}/'+view:view for view in PROJECT_VIEWS}}
CSP="default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; object-src 'none'; form-action 'self'"

def build(bucket,output,*,yandex_id,access_code,base_gateway=None):
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]',bucket):raise ValueError('Укажите отдельный бакет статики')
    if not (yandex_id or access_code):raise ValueError('Выберите способы входа как в folio-api')
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    gateway=yaml.safe_load(Path(base_gateway or ROOT/'infrastructure/gateway.generated.yaml').read_text(encoding='utf-8'))
    prefix='folio-ui/'+hashlib.sha256(b''.join(p.read_bytes() for p in sorted((ROOT/'templates').rglob('*')) if p.is_file())+Path(__file__).read_bytes()+str((yandex_id,access_code)).encode()).hexdigest()[:16]
    objects={}
    for route,name in PAGES.items():
        page=render_platform('/help/start' if route=='/help' else route,yandex_id_enabled=yandex_id,access_code_enabled=access_code)
        page=page.replace('<head>','<head><meta http-equiv="Content-Security-Policy" content="'+CSP+'"><meta name="referrer" content="no-referrer">',1)
        key=prefix+'/'+name+'.html';objects[key]=page
        op=gateway['paths'][route]['get'];sa=op['x-yc-apigateway-integration']['service_account_id']
        op['x-yc-apigateway-integration']={'type':'object_storage','bucket':bucket,'object':key,'service_account_id':sa}
    # Одна анонимная оболочка для всех идентификаторов; идентификатор берётся только из проверенного пути.
    # При сборке не формируется защищённое содержимое и не встраиваются сессии.
    for route,view in PROJECT_ROUTES.items():
        page=render_platform('/projects/'+PROJECT_ID+'/'+view,yandex_id_enabled=yandex_id,access_code_enabled=access_code)
        page=page.replace('<head>','<head><meta http-equiv="Content-Security-Policy" content="'+CSP+'"><meta name="referrer" content="no-referrer">',1)
        marker='const apiId='+json.dumps(PROJECT_ID)
        if marker not in page:raise ValueError('Project shell bootstrap changed')
        bootstrap=r"""const routeMatch=/^\/projects\/([a-z0-9][a-z0-9-]{0,63})(?:\/(?:overview|logs|import|runs|integration|settings|spec))?$/.exec(location.pathname);if(!routeMatch){location.replace('/');return;}const actualId=routeMatch[1];for(const node of document.querySelectorAll('a[href],a[download]')){for(const attr of ['href','download']){const value=node.getAttribute(attr);if(value&&value.includes('folio-static-project-placeholder'))node.setAttribute(attr,value.replaceAll('folio-static-project-placeholder',actualId));}}const idLabel=document.getElementById('integrationApiId');if(idLabel)idLabel.textContent=actualId;const apiId=actualId"""
        page=page.replace(marker,bootstrap,1)
        key=prefix+'/project-'+view+'.html';objects[key]=page
        op=gateway['paths'][route]['get'];sa=op['x-yc-apigateway-integration']['service_account_id']
        op['x-yc-apigateway-integration']={'type':'object_storage','bucket':bucket,'object':key,'service_account_id':sa}
    for status in (403,404,500,502,503,504):
        page=error_page(status)['body'].replace('<head>','<head><meta http-equiv="Content-Security-Policy" content="'+CSP+'"><meta name="referrer" content="no-referrer">',1)
        objects[prefix+'/errors/'+str(status)+'.html']=page
    # Универсальный маршрут остаётся на сервере: неизвестные маршруты API должны возвращать JSON,
    # а загрузка закрытых документов должна выполняться сервером.
    for key,page in objects.items():
        raw=page.encode();assert len(raw)<2_400_000
        dest=output/'objects'/key;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(raw)
    (output/'Gateway.static.yaml').write_text(yaml.safe_dump(gateway,allow_unicode=True,sort_keys=False),encoding='utf-8')
    manifest={'bucket':bucket,'prefix':prefix,'routes':{**PAGES,**PROJECT_ROUTES},'objects':{k:hashlib.sha256(v.encode()).hexdigest() for k,v in objects.items()},'content_type':'text/html; charset=utf-8','cache_control':'no-cache','auth':{'yandex_id':yandex_id,'access_code':access_code}}
    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return manifest

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bucket',required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--yandex-id',action='store_true');p.add_argument('--access-code',action='store_true');p.add_argument('--base-gateway',type=Path);a=p.parse_args();print(json.dumps(build(a.bucket,a.output,yandex_id=a.yandex_id,access_code=a.access_code,base_gateway=a.base_gateway),ensure_ascii=False,indent=2))

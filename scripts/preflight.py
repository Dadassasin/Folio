# Выполняет предварительную проверку конфигурации.
"""Автономная предварительная проверка готовности без создания ресурсов и вывода секретов."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys
from zipfile import ZipFile
from cloud_common import ROOT, select_env, validate_cloud


def check_gateway(root=ROOT, generator_id=None):
    import yaml
    read = lambda name: yaml.safe_load((root / name).read_text(encoding='utf-8'))
    platform = read('api/platform.yaml')['paths']
    template = read('infrastructure/gateway.template.yaml')['paths']
    gateway = read('infrastructure/gateway.generated.yaml')['paths']
    mandatory = {'/auth/yandex/start', '/auth/yandex/callback', '/api/session', '/help',
                 '/api/projects', '/api/projects/{api_id}/logs', '/projects/{api_id}/docs',
                 '/projects/{api_id}/docs.md', '/proxy/{api_id}', '/proxy/{api_id}/{proxy_path+}'}
    if not mandatory <= gateway.keys() or template.keys() != gateway.keys() or not platform.keys() <= gateway.keys():
        raise ValueError('Gateway routes missing or generated gateway is stale')
    roles = {}; ids = set()
    for path, group in template.items():
        if group.keys() != gateway[path].keys():
            raise ValueError('Gateway methods differ from template')
        if path in platform and not platform[path].keys() <= group.keys():
            raise ValueError('Gateway methods missing from platform contract')
        for method, op in group.items():
            if method == 'parameters': continue
            actual = gateway[path][method]
            a = actual['x-yc-apigateway-integration']; t = op['x-yc-apigateway-integration']
            if a['type'] != 'cloud_functions' or a['payload_format_version'] != '0.1' or 'security' in actual:
                raise ValueError('Unexpected Gateway integration')
            for key in ('function_id', 'service_account_id'):
                value = a[key]
                if not isinstance(value,str) or not __import__('re').fullmatch('[a-z0-9]{10,64}', value):
                    raise ValueError('Invalid Gateway resource ID')
                role = t[key]
                if roles.setdefault(role,value) != value: raise ValueError('Inconsistent Gateway resource ID')
            if actual['operationId'] in ids: raise ValueError('Duplicate operationId')
            ids.add(actual['operationId'])
            expected = {**op, 'x-yc-apigateway-integration': {**t, 'function_id':a['function_id'],'service_account_id':a['service_account_id']}}
            if actual != expected: raise ValueError('Generated Gateway differs from template')
    if generator_id and (not __import__('re').fullmatch('[a-z0-9]{10,64}',generator_id) or roles.get('__API_FUNCTION_ID__') == generator_id):
        raise ValueError('Private generator ID must be valid and distinct from HTTP API')
    if '__GEN_FUNCTION_ID__' in roles:raise ValueError('Generator must not be a public Gateway integration')
    return len(ids)


def check_package(root=ROOT):
    manifest = json.loads((root / 'deployment/functions.manifest.json').read_text(encoding='utf-8'))
    archive_path = root / 'deployment/functions.zip'
    if hashlib.sha256(archive_path.read_bytes()).hexdigest() != manifest['sha256']:
        raise ValueError('Archive checksum mismatch')
    with ZipFile(archive_path) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())) or set(archive.namelist()) != set(manifest['files']):
            raise ValueError('Archive file list mismatch')
        for name, digest in manifest['files'].items():
            if hashlib.sha256(archive.read(name)).hexdigest() != digest or hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
                raise ValueError('Stale archive entry')
        if any('.env' in name or '__pycache__' in name for name in archive.namelist()):
            raise ValueError('Unexpected file in deployment archive')
        from check_release_secrets import scan
        from api_autodoc.secret_guard import credentials
        if scan(archive,credentials()): raise ValueError('Secret audit failed')
    return len(manifest['files'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cloud-config', action='store_true')
    parser.add_argument('--env-file', type=Path)
    parser.add_argument('--source-only', action='store_true', help='Skip dependency and formal validator checks; not deployment approval')
    args = parser.parse_args()
    select_env(args.env_file)
    from api_autodoc.config import Config
    from api_autodoc.analyzer import parse_spec
    cfg = Config(); cfg.validate()
    if args.cloud_config: validate_cloud(cfg)
    if not args.source_only:
        from packaging.requirements import Requirement
        from packaging.version import Version
        for line in (ROOT / 'requirements-cloud.lock').read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.startswith('#'): continue
            req = Requirement(line)
            if Version(importlib.metadata.version(req.name)) not in req.specifier:
                raise ValueError('Dependency version mismatch: ' + req.name)
    for name in ('products','tasks','platform'):
        raw=(ROOT / f'api/{name}.yaml').read_bytes()
        parse_spec(raw)
        if not args.source_only:
            import yaml
            from openapi_spec_validator import validate_spec
            validate_spec(yaml.safe_load(raw))
    routes=check_gateway(generator_id=cfg.generator_function_id if args.cloud_config else None)
    files=check_package()
    print(f'PASS: {routes} Gateway operations, {files} archive entries, hashes, local spec parsing, secret scan')
    print('SKIP: pinned dependencies and formal validation' if args.source_only else 'PASS: dependencies and formal OpenAPI validation')
    print('NOT VERIFIED: actual cloud connections, IAM, dependency build and live Gateway')


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('FAIL:', type(exc).__name__, '- check configuration, dependencies and deployment files')
        sys.exit(1)

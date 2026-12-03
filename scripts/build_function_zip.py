# Собирает воспроизводимый архив облачных функций и контрольные суммы.
"""Воспроизводимый ZIP исходников; Cloud Functions устанавливает requirements.txt при сборке."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent.parent


def build(output=None):
    output = Path(output) if output else ROOT / 'deployment/functions.zip'
    output.parent.mkdir(parents=True, exist_ok=True)
    files = [ROOT / 'index.py', ROOT / 'requirements.txt', ROOT / 'requirements-cloud.lock',
             *sorted((ROOT / 'api_autodoc').rglob('*.py')),
             *sorted(p for p in (ROOT / 'templates').rglob('*') if p.is_file() and p.suffix in {'.html','.css','.js'}), *sorted((ROOT / 'api').glob('*.yaml')),
             ROOT / 'infrastructure/schema.yql', ROOT / 'infrastructure/platform_schema.yql']
    # Не допускаем упаковку служебных учётных данных, случайно вставленных в исходники.
    import sys
    sys.path.insert(0,str(ROOT))
    from dotenv import dotenv_values
    from api_autodoc.secret_guard import ENV, credentials, reject
    env=dotenv_values(ROOT/'.env') if (ROOT/'.env').is_file() else {}
    protected=credentials(extra=[env.get(k,'') for k in ENV])
    for file in files:reject(file.read_bytes(),protected)
    manifest = {}
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for file in sorted(files):
            name = file.relative_to(ROOT).as_posix()
            content = file.read_bytes()
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, content)
            manifest[name] = hashlib.sha256(content).hexdigest()
    output.with_suffix('.manifest.json').write_text(json.dumps({
        'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'files': manifest
    }, indent=2), encoding='utf-8')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path)
    print('Created', build(parser.parse_args().output))

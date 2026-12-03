# Проверяет релизные файлы на наличие секретов.
"""Автономный аудит ZIP. Выводятся только имена файлов и категории, не совпавшие значения."""
import argparse
import io
import re
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from dotenv import dotenv_values
from api_autodoc.secret_guard import ENV, TOKEN, credentials, contains

PATTERNS={
    'vendor token': TOKEN,
    'AWS access key shape':re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
    'private key':re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'OpenAI key shape':re.compile(r'\bsk-[A-Za-z0-9_-]{24,}\b'),
}


def scan(archive,protected=(),prefix='',depth=0):
    findings=[]
    for info in archive.infolist():
        if info.is_dir():continue
        path=PurePosixPath(info.filename);name=path.name.lower();label=prefix+info.filename
        if (name.startswith('.env') and name not in ('.env.example','.env.cloud.example') or
            name.endswith(('.sqlite','.sqlite3','.db','.db-wal','.db-shm','.pem','.key','.pfx','.p12')) or
            name in ('credentials.json','authorized_key.json') or 'data' in path.parts):
            findings.append((label,'private data filename'));continue
        content=archive.read(info)
        if name.endswith('.zip'):
            if depth>=2:findings.append((label,'uninspected nested ZIP'))
            else:
                with ZipFile(io.BytesIO(content)) as nested:findings.extend(scan(nested,protected,label+'!',depth+1))
            continue
        if contains(content,protected):findings.append((label,'configured credential'))
        text=content.decode('utf-8','replace')
        for category,pattern in PATTERNS.items():
            if pattern.search(text):findings.append((label,category))
    return findings


def main():
    p=argparse.ArgumentParser();p.add_argument('archive',nargs='+',type=Path);p.add_argument('--env-file',type=Path,default=ROOT/'.env');a=p.parse_args()
    values=dotenv_values(a.env_file) if a.env_file.is_file() else {}
    protected=credentials(extra=[values.get(k,'') for k in ENV])
    failed=False
    for path in a.archive:
        with ZipFile(path) as z:findings=scan(z,protected)
        print(path.name+': '+('FAIL' if findings else 'PASS'))
        for name,category in findings:print('  '+name+': '+category)
        failed|=bool(findings)
    raise SystemExit(1 if failed else 0)

if __name__=='__main__':main()

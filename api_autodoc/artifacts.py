# Работает с файлами локально или через S3-совместимое объектное хранилище.
"""Текстовые артефакты в локальном каталоге или Object Storage."""
from pathlib import Path
import os
import tempfile
import re
import shutil

def validate_prefix(prefix):
    if not re.fullmatch(r"apis/[a-z0-9][a-z0-9-]{0,63}/", prefix):
        raise ValueError("Недопустимая область удаления")


class LocalArtifacts:
    def __init__(self, path):
        self.root = Path(path)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key, data, content_type='text/plain; charset=utf-8'):
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError('Недопустимый путь к объекту')
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
                temporary = Path(out.name)
                out.write(data if isinstance(data,bytes) else data.encode('utf-8'))
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def delete(self, key):
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()) or target == self.root.resolve():
            raise ValueError('Недопустимый путь к объекту')
        target.unlink(missing_ok=True)

    def delete_prefix(self, prefix):
        validate_prefix(prefix)
        target = self.root / prefix
        if target.is_symlink() or not target.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Недопустимый путь к проекту")
        if target.exists():
            shutil.rmtree(target)

    def get(self, key):
        target=(self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise ValueError('Недопустимый путь к объекту')
        return target.read_bytes()

from .resilience import storage_operation

class S3Artifacts:
    def __init__(self, bucket, endpoint):
        import threading
        self.bucket,self.endpoint=bucket,endpoint
        self._s3=None;self._client_lock=threading.Lock()

    @property
    def s3(self):
        if self._s3 is None:
            with self._client_lock:
                if self._s3 is None:
                    import boto3
                    from botocore.config import Config
                    self._s3=boto3.client('s3',endpoint_url=self.endpoint,config=Config(connect_timeout=3,read_timeout=10,retries={'max_attempts':2,'mode':'standard'}))
        return self._s3

    @s3.setter
    def s3(self,value):
        self._s3=value

    @storage_operation
    def put(self,key,data,content_type='text/plain; charset=utf-8'):
        self.s3.put_object(Bucket=self.bucket, Key=key,
                           Body=data if isinstance(data,bytes) else data.encode('utf-8'),
                           ContentType=content_type)

    @storage_operation
    def download_url(self,key,content_type,content_disposition=None):
        params={'Bucket':self.bucket,'Key':key,'ResponseContentType':content_type}
        if content_disposition:params['ResponseContentDisposition']=content_disposition
        return self.s3.generate_presigned_url('get_object',Params=params,ExpiresIn=300)

    @storage_operation
    def delete(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    @storage_operation
    def get(self,key):
        try:
            return self.s3.get_object(Bucket=self.bucket,Key=key)['Body'].read()
        except Exception as exc:
            if getattr(exc,'response',{}).get('Error',{}).get('Code') in ('NoSuchKey','404','NotFound'):
                raise FileNotFoundError(key) from None
            raise

    @storage_operation
    def delete_prefix(self, prefix):
        validate_prefix(prefix)
        versioned = self.s3.get_bucket_versioning(Bucket=self.bucket).get('Status') in ('Enabled','Suspended')
        # Повторно получаем список с начала после каждой порции; маркеры пагинации могут
        # ссылаться на только что удалённые объекты.
        while True:
            if versioned:
                page = self.s3.list_object_versions(Bucket=self.bucket, Prefix=prefix, MaxKeys=500)
                objects = [{'Key':o['Key'],'VersionId':o['VersionId']} for o in page.get('Versions',[])+page.get('DeleteMarkers',[])]
            else:
                page = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=prefix, MaxKeys=500)
                objects = [{'Key':o['Key']} for o in page.get('Contents',[])]
            if not objects:
                if page.get('IsTruncated'): raise RuntimeError('Incomplete object listing')
                return
            if any(not o['Key'].startswith(prefix) for o in objects): raise RuntimeError('Object outside project')
            result = self.s3.delete_objects(Bucket=self.bucket, Delete={'Objects':objects,'Quiet':True})
            if result.get('Errors'): raise RuntimeError('Object deletion failed')

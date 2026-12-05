"""Object storage adapter: S3/MinIO primary and HMAC-signed local store for zero-infra dev."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

import boto3
from botocore.client import Config as BotoConfig

from scholium_api.config import Settings, get_settings


class StorageAdapter(Protocol):
    async def put_bytes(
        self, key: str, data: bytes, content_type: str = "application/pdf"
    ) -> None: ...

    async def get_bytes(self, key: str) -> bytes: ...

    async def delete_object(self, key: str) -> None: ...

    async def generate_presigned_get_url(self, key: str, expires_seconds: int = 300) -> str: ...


class LocalStorageAdapter:
    """Stores objects under a private local directory and mints HMAC-signed URLs."""

    def __init__(self, settings: Settings) -> None:
        self.root = settings.local_storage_dir.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.secret = settings.jwt_secret_key.get_secret_value().encode("utf-8")
        self.public_api_url = settings.public_api_url.rstrip("/")

    def _safe_path(self, key: str) -> Path:
        raw_parts = Path(key).parts
        if ".." in raw_parts or key.startswith("/"):
            raise ValueError("Invalid storage key path.")
        clean_key = key.lstrip("/")
        target = (self.root / clean_key).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError("Invalid storage key path.")
        return target

    def sign_key(self, key: str, exp: int) -> str:
        msg = f"{key}:{exp}".encode()
        return hmac.new(self.secret, msg, hashlib.sha256).hexdigest()

    def verify_signature(self, key: str, exp: int, sig: str) -> bool:
        if exp < int(time.time()):
            return False
        expected = self.sign_key(key, exp)
        return hmac.compare_digest(expected, sig)

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)

    async def get_bytes(self, key: str) -> bytes:
        target = self._safe_path(key)
        return await asyncio.to_thread(target.read_bytes)

    async def delete_object(self, key: str) -> None:
        target = self._safe_path(key)
        await asyncio.to_thread(target.unlink, True)

    async def generate_presigned_get_url(self, key: str, expires_seconds: int = 300) -> str:
        exp = int(time.time()) + expires_seconds
        sig = self.sign_key(key, exp)
        encoded_key = quote(key, safe="/")
        return f"{self.public_api_url}/v1/storage/objects/{encoded_key}?exp={exp}&sig={sig}"


class S3StorageAdapter:
    """S3 / MinIO object storage adapter."""

    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=(
                settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
            ),
            region_name=settings.s3_region,
            config=BotoConfig(signature_version="s3v4"),
        )

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        await asyncio.to_thread(
            self.client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    async def get_bytes(self, key: str) -> bytes:
        resp = await asyncio.to_thread(self.client.get_object, Bucket=self.bucket, Key=key)
        return await asyncio.to_thread(resp["Body"].read)

    async def delete_object(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def generate_presigned_get_url(self, key: str, expires_seconds: int = 300) -> str:
        return await asyncio.to_thread(
            self.client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_seconds,
        )


def get_storage_adapter(settings: Settings | None = None) -> StorageAdapter:
    cfg = settings or get_settings()
    if cfg.storage_backend == "s3":
        return S3StorageAdapter(cfg)
    return LocalStorageAdapter(cfg)

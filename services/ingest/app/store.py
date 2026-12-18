"""Object storage behind a tiny interface: an S3-compatible store in docker, a directory in tests."""

import time
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class S3Store:
    def __init__(self, endpoint: str, key: str, secret: str, bucket: str):
        self.endpoint, self.key, self.secret, self.bucket = endpoint, key, secret, bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=key,
            aws_secret_access_key=secret,
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
        )

    def ensure_bucket(self, attempts: int = 30) -> None:
        for attempt in range(attempts):
            try:
                self.client.create_bucket(Bucket=self.bucket)
                return
            except ClientError as exc:
                if exc.response["Error"]["Code"] in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                    return
                if attempt == attempts - 1:
                    raise
            except Exception:
                if attempt == attempts - 1:
                    raise
            time.sleep(2)

    def put(self, key: str, body: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body)

    def put_if_absent(self, key: str, body: bytes) -> bool:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, IfNoneMatch="*")
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "PreconditionFailed":
                return False
            raise

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def list(self, prefix: str) -> list[tuple[str, float]]:
        """(key, last-modified epoch seconds) for every object under prefix."""
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
        return [(o["Key"], o["LastModified"].timestamp()) for page in pages for o in page.get("Contents", [])]

    def uri(self, pattern: str) -> str:
        return f"s3://{self.bucket}/{pattern}"

    def configure_duckdb(self, con) -> None:
        def quote(value: str) -> str:
            return "'" + value.replace("'", "''") + "'"

        scheme, host = self.endpoint.split("://", 1)
        con.execute("LOAD httpfs")
        con.execute(
            f"CREATE SECRET (TYPE s3, KEY_ID {quote(self.key)}, SECRET {quote(self.secret)}, "
            f"ENDPOINT {quote(host)}, URL_STYLE 'path', USE_SSL {str(scheme == 'https').lower()}, REGION 'us-east-1')"
        )


class LocalStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def put(self, key: str, body: bytes) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def put_if_absent(self, key: str, body: bytes) -> bool:
        if self.exists(key):
            return False
        self.put(key, body)
        return True

    def exists(self, key: str) -> bool:
        return (self.root / key).is_file()

    def get(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def delete(self, key: str) -> None:
        (self.root / key).unlink(missing_ok=True)

    def list(self, prefix: str) -> list[tuple[str, float]]:
        return [
            (p.relative_to(self.root).as_posix(), p.stat().st_mtime)
            for p in (self.root / prefix).rglob("*")
            if p.is_file()
        ]

    def uri(self, pattern: str) -> str:
        return f"{self.root}/{pattern}"

    def configure_duckdb(self, con) -> None:
        pass

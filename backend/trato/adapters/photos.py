"""S3 photo store: `pending/<sha256>.jpg` until a deal names it, then `sealed/<sha256>.jpg`."""

from __future__ import annotations

import hashlib
from typing import Any

import boto3
from botocore.exceptions import ClientError

from trato.ports import PhotoUnknown

URL_TTL_S = 600
_MISSING = {"404", "NoSuchKey", "NotFound"}


class S3PhotoStore:
    def __init__(self, bucket: str, client: Any = None) -> None:
        self.bucket = bucket
        self.s3 = client or boto3.client("s3")

    def put_pending(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.s3.put_object(
            Bucket=self.bucket,
            Key=f"pending/{sha}.jpg",
            Body=data,
            ContentType="image/jpeg",
            ServerSideEncryption="AES256",
        )
        return sha

    def seal(self, sha256s: tuple[str, ...]) -> None:
        for sha in sha256s:  # check all first, so a refusal copies nothing
            try:
                self.s3.head_object(Bucket=self.bucket, Key=f"pending/{sha}.jpg")
            except ClientError as e:
                if str(e.response.get("Error", {}).get("Code")) in _MISSING:
                    raise PhotoUnknown(sha) from e
                raise
        for sha in sha256s:
            self.s3.copy_object(
                Bucket=self.bucket,
                Key=f"sealed/{sha}.jpg",
                CopySource={"Bucket": self.bucket, "Key": f"pending/{sha}.jpg"},
                ContentType="image/jpeg",
                MetadataDirective="REPLACE",
                ServerSideEncryption="AES256",
            )

    def release(self, sha256s: tuple[str, ...]) -> None:
        for sha in sha256s:  # sealed once: seeing a hash is not owning it
            self.s3.delete_object(Bucket=self.bucket, Key=f"pending/{sha}.jpg")

    def url(self, sha256: str) -> str:
        return self.s3.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": f"sealed/{sha256}.jpg"}, ExpiresIn=URL_TTL_S
        )

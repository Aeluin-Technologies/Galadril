"""Type the S3 session surface used by Galadril's asynchronous adapters."""

from contextlib import AbstractAsyncContextManager
from typing import Literal

from botocore.config import Config
from types_aiobotocore_s3 import S3Client

class Session:
    def client(
        self,
        service_name: Literal["s3"],
        region_name: str | None = None,
        *,
        endpoint_url: str | None = None,
        aws_access_key_id: str | None = None,
        aws_secret_access_key: str | None = None,
        config: Config | None = None,
    ) -> AbstractAsyncContextManager[S3Client]: ...

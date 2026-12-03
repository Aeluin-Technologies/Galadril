"""Type the locked Hugging Face artifact download APIs without untyped options."""

from pathlib import Path
from typing import Literal, TypedDict, Unpack, overload

from huggingface_hub.file_download import DryRunFileInfo as DryRunFileInfo
from tqdm.std import tqdm

class _DownloadOptions(TypedDict, total=False):
    repo_type: str | None
    revision: str | None
    library_name: str | None
    library_version: str | None
    cache_dir: str | Path | None
    local_dir: str | Path | None
    user_agent: dict[str, object] | str | None
    force_download: bool
    etag_timeout: float
    token: bool | str | None
    local_files_only: bool
    headers: dict[str, str] | None
    endpoint: str | None
    tqdm_class: type[tqdm[object]] | None

class _FileDownloadOptions(_DownloadOptions, total=False):
    subfolder: str | None

class _SnapshotOptions(_DownloadOptions, total=False):
    allow_patterns: list[str] | str | None
    ignore_patterns: list[str] | str | None
    max_workers: int

@overload
def hf_hub_download(
    repo_id: str,
    filename: str,
    *,
    dry_run: Literal[False] = False,
    **options: Unpack[_FileDownloadOptions],
) -> str: ...
@overload
def hf_hub_download(
    repo_id: str,
    filename: str,
    *,
    dry_run: Literal[True],
    **options: Unpack[_FileDownloadOptions],
) -> DryRunFileInfo: ...
@overload
def hf_hub_download(
    repo_id: str,
    filename: str,
    *,
    dry_run: bool,
    **options: Unpack[_FileDownloadOptions],
) -> str | DryRunFileInfo: ...
@overload
def snapshot_download(
    repo_id: str,
    *,
    dry_run: Literal[False] = False,
    **options: Unpack[_SnapshotOptions],
) -> str: ...
@overload
def snapshot_download(
    repo_id: str,
    *,
    dry_run: Literal[True],
    **options: Unpack[_SnapshotOptions],
) -> list[DryRunFileInfo]: ...
@overload
def snapshot_download(
    repo_id: str,
    *,
    dry_run: bool,
    **options: Unpack[_SnapshotOptions],
) -> str | list[DryRunFileInfo]: ...

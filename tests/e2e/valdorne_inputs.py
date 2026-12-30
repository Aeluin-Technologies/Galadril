"""Load only pinned public scenario inputs and verify a local IMAP round trip."""

import argparse
import asyncio
import hashlib
import json
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import perf_counter

from benchmark_mail import Collection, collect_accounts
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.models import MailMessage
from galadril_plugins.utils.sync.envelope import attachment_bytes
from mail_fixture import LocalAccount

MANIFEST_SHA256 = (
    "2d7f24db2f56507e11ff2c1ab7076a02e6fbc444ea2049774e8a9ba77f71fd96"
)


def specialist_skills(*, writing: bool) -> tuple[str, ...]:
    """Bind the public REP mission to a distinct research and writing scope."""
    phase = (
        ("redaction",)
        if writing
        else ("faits", "normes", "jurisprudence", "objections")
    )
    return tuple(
        "contentieux_administratif.skill." + name
        for name in ("fond", "procedure", *phase)
    )


def reference_day(mission: str) -> date:
    """Parse the single operator-authored civil date without consulting the host clock."""
    months: tuple[str, ...] = tuple(
        "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
    )
    dates = list(
        re.finditer(
            r"(?im)^Date de référence *: *(\d{1,2}) +([a-zéû]+) +(\d{4})(?=,|$)",
            mission,
        )
    )
    if len(dates) != 1:
        raise ValueError("Missing or conflicting reference date")
    day, month, year = dates[0].group(1), dates[0].group(2), dates[0].group(3)
    return date(int(year), months.index(month.lower()) + 1, int(day))


@dataclass(frozen=True)
class Scenario:
    """Operator-only inputs. Neither the fixture path nor either account is a model input."""

    primary: LocalAccount = field(repr=False)
    negative: LocalAccount = field(repr=False)
    documents: dict[str, bytes] = field(repr=False)
    mission: str = field(repr=False)

    @classmethod
    def load(cls, root: Path) -> "Scenario":
        """Read the fixed public allowlist. Reject replaced or redirected content."""
        manifest = root / "SHA256SUMS"
        if root.is_symlink() or manifest.is_symlink():
            raise ValueError("Unexpected corpus link")
        raw = manifest.read_bytes()
        if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
            raise ValueError("Unrecognized corpus version")
        folders: dict[str, list[bytes]] = {
            "mailboxes/traverses/INBOX": [],
            "mailboxes/traverses/Sent": [],
            "mailboxes/levant/INBOX": [],
        }
        documents: dict[str, bytes] = {}
        mission = ""
        for row in raw.decode().splitlines():
            digest, name = row.split("  ", 1)
            parent, _, filename = name.rpartition("/")
            if (
                parent not in folders
                and parent != "library"
                and name != "mission_agent.md"
            ):
                continue
            path = root / name
            if (
                path.resolve(strict=True) != root.resolve() / name
                or not path.is_file()
            ):
                raise ValueError("Unexpected corpus path")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Corrupt corpus input")
            if parent in folders:
                folders[parent].append(data)
            elif parent == "library":
                documents[filename] = data
            else:
                mission = data.decode()
        if (
            not mission
            or len(documents) != 10
            or list(map(len, folders.values())) != [276, 24, 24]
        ):
            raise ValueError("Incomplete public inputs")
        return cls(
            LocalAccount(
                "contact@traverses-valdorne.test",
                {
                    folder: tuple(folders[f"mailboxes/traverses/{folder}"])
                    for folder in ("INBOX", "Sent")
                },
            ),
            LocalAccount(
                "contact@ateliers-levant.test",
                {"INBOX": tuple(folders["mailboxes/levant/INBOX"])},
            ),
            documents,
            mission,
        )


def _fingerprint(message: MailMessage) -> str:
    fields = message.model_dump_json(
        exclude={"reference", "thread_reference", "thread_number", "historical"}
    )
    return hashlib.sha256(fields.encode()).hexdigest()


def verify_public_mail(
    data: Scenario, collection: Collection
) -> dict[str, int]:
    """Compare every public occurrence without disclosing any message to the solver."""
    expected = Counter(
        _fingerprint(parse_message(source))
        for batch in data.primary.folders.values()
        for source in batch
    )
    messages = collection.primary.messages()
    if Counter(_fingerprint(message) for _, message in messages) != expected:
        raise AssertionError("MIME projection changed during collection")
    attachments = [
        attachment_bytes(part)[1].sha256
        for _, message in messages
        for part in message.attachments
    ]
    return {
        "messages": len(messages),
        "distinct_message_ids": len({m.message_id for _, m in messages}),
        "replies": sum(bool(m.in_reply_to) for _, m in messages),
        "copies": sum(m.copy_count for _, m in messages),
        "attachments": len(attachments),
        "distinct_attachment_digests": len(set(attachments)),
        "negative_tenant_count": collection.counts[1],
        "cross_account_denials": collection.refusals,
        "replayed": sum(collection.replayed),
        "library_inputs_verified": len(data.documents),
    }


def main() -> None:
    """Run the mail preflight in a fresh temporary directory. Emit aggregate counts only."""

    class Options(argparse.Namespace):
        corpus: Path

    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    args = parser.parse_args(namespace=Options())
    start = perf_counter()
    data = Scenario.load(args.corpus)
    with tempfile.TemporaryDirectory() as work:
        loaded = perf_counter()
        collection = asyncio.run(
            collect_accounts(Path(work), data.primary, data.negative)
        )
        collected = perf_counter()
        counts = verify_public_mail(data, collection)
    print(
        json.dumps(
            {
                "stage": "imap_preflight",
                "manifest_sha256": MANIFEST_SHA256,
                **counts,
                "load_ms": round((loaded - start) * 1000),
                "sync_ms": round((collected - loaded) * 1000),
                "total_ms": round((perf_counter() - start) * 1000),
            }
        )
    )


if __name__ == "__main__":
    main()

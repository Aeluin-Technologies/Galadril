"""Private, one-shot exchange between the Docker runner and the native test."""

import hashlib
import json
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict, TypeAdapter

_PUBLIC_FIELDS = frozenset(
    {
        "procedure",
        "nature",
        "brief",
        "brief_number",
        "position",
        "quality",
        "address_intro",
        "coparties",
        "opponent_names",
        "coparty_names",
        "opponents",
        "court",
        "number",
        "document_date",
        "signature_city",
        "contested",
        "subject",
        "facts",
        "body",
        "exhibits",
        "references",
        "relief",
    }
)


class Receipt(BaseModel):
    """Match the exact public projection and compiled bytes across executors."""

    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True
    )
    request: str
    pdf: str

    @classmethod
    def measure(cls, payload: bytes, content: bytes) -> "Receipt":
        return cls(
            request=hashlib.sha256(payload).hexdigest(),
            pdf=hashlib.sha256(content).hexdigest(),
        )


def has_inventory(fields: dict[str, str]) -> bool:
    """Distinguish a missing inventory from an explicit filing without exhibits.

    A reference to a prior production can remain in prose. Structured exhibit
    locators and numbered chronology entries belong to this filing only.
    """
    exhibits = fields.get("exhibits")
    if exhibits and exhibits.strip():
        return True
    if exhibits != "" or fields.get("nature") not in {
        "memoire",
        "note-delibere",
        "reponse-mediation",
        "demande-instruction",
        "renouvellement-instruction",
    }:
        raise ValueError("Invalid public variables")
    body = fields.get("body", "")
    facts = fields.get("facts", "")
    if (
        not body.strip()
        or any(
            marker in field
            for marker in ("||P|", "||C|", "||I|", "||D|", "[piece:")
            for field in (body, facts)
        )
        or any(row and not row.startswith("0|") for row in facts.split("\n\n"))
    ):
        raise ValueError("Unbound exhibit reference")
    return False


def public_fields(payload: bytes) -> dict[str, str]:
    """Accept only a bounded projection without late-bound fields."""
    if len(payload) > 500_000:
        raise ValueError("Oversized pleading projection")
    try:
        fields = TypeAdapter(dict[str, str]).validate_json(payload, strict=True)
    except ValueError:
        raise ValueError("Invalid pleading projection") from None
    _ = has_inventory(fields)
    if not _PUBLIC_FIELDS.issuperset(fields):
        raise ValueError("Invalid public variables")
    if number := fields.get("brief_number"):
        if fields.get("nature") != "memoire" or not re.fullmatch(
            r"[1-9][0-9]{0,3}", number
        ):
            raise ValueError("Invalid brief number")
    return fields


def exchange(directory: Path, variables: dict[str, str]) -> bytes:
    """Publish once into an empty private spool and require a matching receipt."""
    if (
        not directory.is_absolute()
        or directory.is_symlink()
        or directory.stat().st_mode & 0o077
        or any(directory.iterdir())
    ):
        raise ValueError("Expected a fresh private compiler spool")
    payload = json.dumps(variables, sort_keys=True).encode()
    public_fields(payload)
    staged = directory / "staging"
    with staged.open("xb") as stream:
        stream.write(payload)
    staged.rename(directory / "request.json")
    print("E2E stage: awaiting network-disabled compiler", flush=True)
    for _ in range(360):
        if (directory / "failed").exists():
            raise RuntimeError("Dedicated worker rejected the document")
        if (directory / "done").exists():
            break
        time.sleep(0.5)
    else:
        raise TimeoutError("Dedicated compiler deadline")
    record = directory / "render.json"
    document = directory / "requete.pdf"
    for path, limit in ((record, 512), (document, 16_000_000)):
        if (
            path.is_symlink()
            or not path.is_file()
            or not 0 < path.stat().st_size <= limit
        ):
            raise ValueError("Invalid compiler output")
    receipt = Receipt.model_validate_json(record.read_bytes())
    content = document.read_bytes()
    if not content.startswith(b"%PDF-") or receipt != Receipt.measure(
        payload, content
    ):
        raise ValueError("Mismatched compiler receipt")
    return content


def _relief_text(value: str) -> str:
    """Fold typographical differences introduced by Babel and PDF extraction."""
    text = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    text = text.replace("'", "’").replace("\u00ad", "")
    text = re.sub(r"\b(\d+)\s*[o°]\s*\)", r"\1°)", text)
    text = re.sub(r"\bn\s*[o°]\s*(s?)\s*(?=\d)", r"n°\1 ", text)
    return re.sub(r"\s+([;:!?])", r"\1", text)


def without_running_footer(
    page: str, court: str, number: int, total: int, first_page: str
) -> str:
    """Remove only a final line matching the first page's court and page series."""
    first = first_page.rstrip().rpartition("\n")[2]
    suffix = f" – {court} 1/{total}"
    title = first.removesuffix(suffix)
    if (
        total < 2
        or not court.strip()
        or title == first
        or not title.startswith(
            ("Requête", "Mémoire", "Pourvoi", "Note", "Correspondance")
        )
    ):
        return page
    body, separator, last = page.rstrip().rpartition("\n")
    if separator and last == f"{title} – {court} {number}/{total}":
        return body
    return page


def check_relief(source: str, rendered: str) -> None:
    """Require the complete ordered list, excluding the formula and signature.

    Follow the approved text when resolving line-end hyphens. A hyphen
    inside an identifier must never disappear just because a line wrapped.
    """
    items = source.split("\n\n")
    if not all(item.strip() for item in items):
        raise ValueError("Missing approved relief")
    expected = _relief_text(
        " ".join(f"{i}°) {item}" for i, item in enumerate(items, start=1))
    )
    actual = _relief_text(rendered)
    cursor = 0
    for part in re.split(r"(?<=\w)- (?=\w)", actual):
        if cursor:
            if expected.startswith("- ", cursor):
                cursor += 2
            elif expected.startswith("-", cursor):
                cursor += 1
            elif not (expected[cursor - 1].isalpha() and part[0].isalpha()):
                raise ValueError("Unexpected hyphen in relief identifier")
        if not expected.startswith(part, cursor):
            raise ValueError("Unexpected or altered relief")
        cursor += len(part)
    if cursor != len(expected):
        raise ValueError("Incomplete rendered relief")


_CALLOUT = re.compile(
    r"pièce\s+n\s*[o°º]\s*(\d+),\s*p\.\s*(\d+)\b", re.IGNORECASE
)


_LINK = re.compile(r"\|\|([NA])\|([^|]+)\|[^|\r\n]+\|\|")
_FONDS = {
    "LEGIARTI": ("N", "codes/article_lc"),
    "CETATEXT": ("A", "ceta/id"),
    "JURITEXT": ("A", "juri/id"),
}


def check_authorities(
    source: str, links: list[tuple[int, str]], main_pages: int
) -> None:
    """Compare native URI annotations to structured authorities, excluding the inventory.

    TeX can split a link at a line break. Require the exact set of official
    destinations and a lower bound on each count, never infer legal relevance.
    """
    required: Counter[str] = Counter()
    for match in _LINK.finditer(source):
        kind, key = match.group(1), match.group(2)
        if tribunal := re.fullmatch(
            r"(TA[0-9]{2,3})-(DTA|ORTA)-([0-9]{7})-([0-9]{8})", key
        ):
            court, category, docket, day = tribunal.groups()
            if kind != "A":
                raise ValueError("Inconsistent legal reference")
            required[
                f"https://opendata.justice-administrative.fr/recherche/shareFile/{court}/{category}_{docket}_{day}"
            ] += 1
            continue
        if not re.fullmatch(r"(?:LEGIARTI|CETATEXT|JURITEXT)[0-9]{12}", key):
            raise ValueError("Malformed legal reference")
        expected, path = _FONDS[key[:8]]
        if kind != expected:
            raise ValueError("Inconsistent legal reference")
        required[f"https://www.legifrance.gouv.fr/{path}/{key}"] += 1
    if len(re.findall(r"\|\|[NA]\|", source)) != required.total():
        raise ValueError("Malformed authority token")
    observed = Counter(url for page, url in links if 1 <= page <= main_pages)
    if (
        observed.total() != len(links)
        or required.keys() != observed.keys()
        or required - observed
    ):
        raise ValueError("Unbound or missing legal link")


def check_callouts(source: str, rendered: str) -> None:
    """Check page-specific references within the same section, counting repeated mentions.

    Include earlier filings so they cannot mask a dropped current reference
    with the same number. Ownership and authorization are checked before rendering.
    """
    label = r"pièce\s+n\s*[o°º]\s*(\d+)\b"
    plain = re.compile(label + r"(?!\s*:)", re.IGNORECASE)
    numbers = Counter(plain.findall(source))
    numbers.update(re.findall(r"\|\|P\|(\d+)\|(?:-|\d+)\|\|", source))
    if numbers - Counter(plain.findall(rendered)):
        raise ValueError("Missing or altered exhibit number")
    titles = Counter(re.findall(r"\|\|[ID]\|(\d+)\|(?:-|\d+)\|\|", source))
    if titles - Counter(
        re.findall(label + r"\s*:\s*\S", rendered, re.IGNORECASE)
    ):
        raise ValueError("Missing exhibit title")
    pin = r"\|\|P\|(\d+)\|(?:-|\d+)\|\|"
    pairs = Counter(re.findall(pin + r"(?= ; " + pin + ")", source))
    adjacent = re.findall(
        label + r"(?:,\s*p\.\s*\d+)?(?=\s*;\s*" + label + ")",
        rendered,
        re.IGNORECASE,
    )
    if pairs - Counter(adjacent):
        raise ValueError("Split or reordered exhibit group")
    required = Counter(_CALLOUT.findall(source))
    required.update(re.findall(r"\|\|P\|(\d+)\|(\d+)\|\|", source))
    if required - Counter(_CALLOUT.findall(rendered)):
        raise ValueError("Missing or altered exhibit page")
    named = Counter(re.findall(r"\|\|[ID]\|(\d+)\|(\d+)\|\|", source))
    printed = re.findall(
        r"pièce\s+n\s*[o°º]\s*(\d+)\s*:\s*(?:(?!pièce\s+n).){1,600}?\(p\.\s*(\d+)\)",
        rendered,
        re.IGNORECASE | re.DOTALL,
    )
    if named - Counter(printed):
        raise ValueError("Missing or altered named exhibit page")


def check_compiled_relief(source: str, rendered: str) -> None:
    """Match the v3 ConclusionsGOL transformation before exact ordered comparison.

    Only the first item selects the infinitive mode for the entire block.
    Never strip a preposition from the PDF or accept a mix of both modes.
    """
    if re.match(r"[A-ZÉÀa-zéà][a-zà-ÿ]+(?:er|ir|re|oir)\s", source):
        if not all(item.strip() for item in source.split("\n\n")):
            raise ValueError("Missing approved relief")
        source = "\n\n".join(
            ("d’" if item.startswith(tuple("AEÉIOUaeéiou")) else "de ") + item
            for item in source.split("\n\n")
        )
    check_relief(source, rendered)

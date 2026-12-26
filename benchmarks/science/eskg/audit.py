"""Aggregate chronology and evidence multiplicity checks, entirely grader-side."""

import hashlib
import mmap
import re
from datetime import datetime
from pathlib import Path

from measure import History

with Path("grader/longmemeval_s_cleaned.json").open("rb") as f:
    data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
if (
    hashlib.sha256(data).hexdigest()
    != "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
):
    raise RuntimeError("Dataset digest mismatch")
duplicates = order = missing = answerdup = post = 0
late_gold = dup_gold = dup_distinct = day_back = late_day = 0
empty = 0
sizes: list[int] = []
for offset in re.finditer(rb"\n    \{", data):
    i = offset.start()
    h = History.model_validate_json(data[i : data.find(b"\n    }", i) + 6])
    sizes.append(len(h.haystack_sessions))
    dates = [
        datetime.strptime(d, "%Y/%m/%d (%a) %H:%M") for d in h.haystack_dates
    ]
    qt = datetime.strptime(h.question_date, "%Y/%m/%d (%a) %H:%M")
    day_back += int(
        [x.date() for x in dates] != sorted(x.date() for x in dates)
    )
    late_day += int(max(dates).date() > qt.date())
    late_gold += int(
        any(
            key in h.answer_session_ids and d > qt
            for key, d in zip(h.haystack_session_ids, dates, strict=True)
        )
    )
    dup_gold += int(
        any(h.haystack_session_ids.count(k) > 1 for k in h.answer_session_ids)
    )
    dup_distinct += int(
        any(
            h.haystack_sessions[j]
            != h.haystack_sessions[h.haystack_session_ids.index(k)]
            for j, k in enumerate(h.haystack_session_ids)
        )
    )
    empty += int(min(dates) > qt)
    order += int(dates != sorted(dates))
    post += int(
        max(dates) > datetime.strptime(h.question_date, "%Y/%m/%d (%a) %H:%M")
    )
    duplicates += int(
        len(set(h.haystack_session_ids)) != len(h.haystack_session_ids)
    )
    answerdup += int(
        len(set(h.answer_session_ids)) != len(h.answer_session_ids)
    )
    missing += int(any(not s for s in h.haystack_sessions))
print("N, min/max sessions", len(sizes), min(sizes), max(sizes))
print(
    "unsorted, future, duplicate ID, duplicate evidence ID, empty sessions",
    order,
    post,
    duplicates,
    answerdup,
    missing,
)
print(
    "late evidence, duplicated evidence, different content for same ID, unsorted days, later days",
    late_gold,
    dup_gold,
    dup_distinct,
    day_back,
    late_day,
)
print("zero time-eligible histories", empty)

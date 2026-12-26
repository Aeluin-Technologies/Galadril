"""Compare cached official retail results and the native customer graph."""

import subprocess
from contextlib import redirect_stderr, redirect_stdout
from os import devnull
from statistics import mean

from retrieval_benchmark import cosine, recall_at

with open(devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
    from official_memory import compare_memory, load_memory

    data, fixture = load_memory()
    report = compare_memory(data, fixture)
print("retail", report["queries"], report["recall_at_5"])

docs = sorted(data.documents, key=lambda d: d.id)
assert len(docs) == 24
edges = [
    (i, j)
    for i, a in enumerate(docs)
    for j, b in enumerate(docs)
    if i < j and a.customer_id == b.customer_id
]
payload = ""
for q in fixture.questions:
    order = sorted(
        range(len(docs)),
        key=lambda i: -cosine(q.query_vector, data.vector(docs[i].text)),
    )
    payload += (
        " ".join(map(str, [*order, len(edges), *(v for e in edges for v in e)]))
        + "\n"
    )
output = subprocess.run(
    ["./probe", "retail"],
    input=payload,
    text=True,
    check=True,
    capture_output=True,
    timeout=60,
).stdout
values = []
for q, line in zip(fixture.questions, output.splitlines(), strict=True):
    scores = list(map(float, line.split()))
    assert len(scores) == len(docs)
    rank = sorted(range(len(docs)), key=lambda i: -scores[i])
    values.append(recall_at([docs[i].id for i in rank], set(q.relevant), 5))
print(
    "native customer projection",
    len(values),
    "queries",
    len(edges),
    "undirected edges",
    mean(values),
)

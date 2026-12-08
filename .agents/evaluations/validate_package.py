"""Offline structural validation of the Galadril skills overlay (stdlib only)."""

import json
import re
import sys
from pathlib import Path

agents = Path(__file__).resolve().parents[1]
errors = []
skills = {}
for path in sorted((agents / "skills").glob("*/SKILL.md")):
    content = path.read_text(encoding="utf-8")
    match = re.match(
        r"^---\nname: ([a-z0-9-]+)\ndescription: >-\n  (.+)\nmetadata:\n  version: \"2\.0\.0\"\n---\n",
        content,
    )
    if not match:
        errors.append(f"Invalid generated frontmatter: {path}")
        continue
    name, description = match.groups()
    if name != path.parent.name or len(name) > 64 or len(description) > 1024:
        errors.append(f"Invalid name or description: {path}")
    if name in skills:
        errors.append(f"Duplicate skill: {name}")
    skills[name] = path
    if len(content.splitlines()) > 500:
        errors.append(f"Skill exceeds 500 lines: {path}")
if len(skills) < 21:
    errors.append(f"Expected at least 21 skills, found {len(skills)}")
for path in agents.rglob("*.md"):
    for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
        if re.match(r"[a-z]+:|#", link):
            continue
        target = (path.parent / link.split("#")[0]).resolve()
        if not target.exists():
            errors.append(f"Missing relative link {link}: {path}")
readme = (agents / "README.md").read_text(encoding="utf-8")
for name in skills:
    if f"skills/{name}/SKILL.md" not in readme:
        errors.append(f"Missing catalog entry: {name}")
data = json.loads(
    (agents / "evaluations" / "cases.json").read_text(encoding="utf-8")
)
ids = set()
for case in data["cases"]:
    if case["id"] in ids or not case["acceptance"]:
        errors.append(f"Invalid case: {case['id']}")
    ids.add(case["id"])
    if (
        case["expected_lead"] is not None
        and case["expected_lead"] not in skills
    ):
        errors.append(f"Unknown lead: {case['id']}")
for error in errors:
    print(error, file=sys.stderr)
if errors:
    sys.exit(1)
print(
    f"PASS: {len(skills)} skills; {len(ids)} unexecuted evaluation scenarios; relative links and catalog valid."
)

"""Build agent-trace.zip and chat_transcript.zip from a Claude data export.

    python code/make_transcript.py "C:\\path\\to\\claude-export.zip"

Only conversations that mention this challenge are kept. API keys and email
addresses are redacted. The existing agent-trace.zip is kept inside the new one.
"""

from __future__ import annotations

import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHALLENGE = re.compile(r"hackerrank[-_ ]orchestrate|marketing_requests\.csv", re.I)
SECRETS = re.compile(
    r"AIza[\w-]{35}|\bAQ\.[\w-]{20,}|gh[pousr]_\w{36}|github_pat_\w{40,}"
    r"|\bgsk_\w{30,}|\bsk-[\w-]{30,}|AKIA[0-9A-Z]{16}"
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")


def own_keys() -> list[str]:
    path, keys = ROOT / ".env", []
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            value = value.strip().strip("\"'")
            if re.search(r"KEY|TOKEN|SECRET", name) and len(value) >= 16:
                keys.append(value)
    return keys


def redact(text: str) -> str:
    for key in own_keys():
        text = text.replace(key, "[REDACTED KEY]")
    return EMAIL.sub("[REDACTED EMAIL]", SECRETS.sub("[REDACTED KEY]", text))


def conversations(archive: zipfile.ZipFile):
    for name in archive.namelist():
        if not name.lower().endswith(".json"):
            continue
        try:
            data = json.loads(archive.read(name).decode("utf-8-sig"))
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("chat_messages"):
                yield item


def main() -> int:
    if len(sys.argv) != 2 or not zipfile.is_zipfile(sys.argv[1]):
        print(__doc__)
        return 2
    kept: dict[str, str] = {}
    with zipfile.ZipFile(sys.argv[1]) as export:
        for index, item in enumerate(conversations(export), 1):
            text = json.dumps(item, ensure_ascii=False, indent=1)
            if CHALLENGE.search(text):
                name = re.sub(r"\W+", "-", str(item.get("uuid") or index))
                kept[f"agent-trace/claude/{name}.json"] = redact(text)
                print(f"Kept: {item.get('name') or 'untitled'} "
                      f"({len(item['chat_messages'])} messages)")
    if not kept:
        print("No conversation about this challenge was found in that export.")
        return 1

    trace, temporary = ROOT / "agent-trace.zip", ROOT / "agent-trace.new.zip"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        if trace.exists():
            with zipfile.ZipFile(trace) as old:
                for name in old.namelist():
                    if not name.endswith("/") and not name.startswith("agent-trace/claude/"):
                        target.writestr(name, old.read(name))
                        print(f"Kept from the earlier trace: {name}")
        for name, text in kept.items():
            target.writestr(name, text)
    temporary.replace(trace)

    outer = ROOT / "chat_transcript.zip"
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as target:
        target.write(ROOT / "log.txt", "log.txt")
        target.write(trace, "agent-trace.zip")

    keys = [key.encode() for key in own_keys()]
    with zipfile.ZipFile(trace) as archive:
        leaks = [n for n in archive.namelist() if any(k in archive.read(n) for k in keys)]
    if any(k in (ROOT / "log.txt").read_bytes() for k in keys):
        leaks.append("log.txt")
    if leaks:
        outer.unlink()
        print(f"STOPPED: your API key is in {', '.join(leaks)}. No ZIP was built.")
        return 1
    print(f"\nREADY: chat_transcript.zip ({outer.stat().st_size / 1e6:.1f} MB) with "
          "log.txt and agent-trace.zip. Your API key is not in it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

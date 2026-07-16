#!/usr/bin/env python3
"""
Prüft einen Obsidian-Vault (sources/ + wiki/) rein deterministisch auf:
- kaputte [[Wikilinks]] (Ziel existiert nicht als .md-Datei)
- verwaiste wiki/-Seiten (keine eingehenden Links)

Nutzung:
    python lint.py /pfad/zum/vault
"""

import argparse
import re
from pathlib import Path

WIKILINK_RE = re.compile(r'\[\[([^\]|#]+)(?:\|[^\]]*)?(?:#[^\]]*)?\]\]')


def all_titles(vault: Path) -> set:
    return {p.stem for p in vault.rglob("*.md")}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vault", type=Path)
    args = ap.parse_args()
    vault = args.vault.resolve()

    titles = all_titles(vault)
    incoming = {t: 0 for t in titles}
    broken = []

    for md_file in vault.rglob("*.md"):
        text = md_file.read_text(encoding="utf-8", errors="ignore")
        for m in WIKILINK_RE.finditer(text):
            target = m.group(1).strip()
            if target in incoming:
                incoming[target] += 1
            else:
                broken.append((str(md_file.relative_to(vault)), target))

    print(f"=== Kaputte Links ({len(broken)}) ===")
    for src, target in broken:
        print(f"  {src} -> [[{target}]]  (Ziel existiert nicht)")

    wiki_dir = vault / "wiki"
    orphans = [t for t in titles if incoming.get(t, 0) == 0
               and (wiki_dir / f"{t}.md").exists()]
    print(f"\n=== Verwaiste Wiki-Seiten ({len(orphans)}) ===")
    for t in orphans:
        print(f"  {t}.md  (keine eingehenden Links)")

    if not broken and not orphans:
        print("Keine Probleme gefunden.")


if __name__ == "__main__":
    main()

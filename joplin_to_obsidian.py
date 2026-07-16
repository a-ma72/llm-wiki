#!/usr/bin/env python3
"""
Konvertiert einen Joplin "MD - Verzeichnis"-Export in eine Obsidian-taugliche
sources/-Struktur:

- löst Joplin-interne Links [Titel](:/noteid) zu [[Zieltitel]] auf
  (per Joplin-SQLite-DB, wenn angegeben; sonst Fallback auf den sichtbaren Linktext)
- lässt Bild-/Resource-Links unverändert (Joplins MD-Export nutzt bereits
  relative Pfade wie ../_resources/hash.png, die Obsidian direkt versteht)
- behält Notizbuch-Ordnerstruktur bei

Nutzung:
    python joplin_to_obsidian.py /pfad/zum/joplin_export /pfad/zum/vault/sources \
        [--joplin-db /pfad/zu/database.sqlite]

Hinweis: Joplin vorher schließen, damit die SQLite-Datei nicht gesperrt ist.
"""

import argparse
import re
import shutil
import sqlite3
from pathlib import Path

NOTE_LINK_RE = re.compile(r'(?<!!)\[([^\]]*)\]\(:/([0-9a-f]{32})\)')


def build_id_to_title_map_from_db(db_path: Path) -> dict:
    """Liest id -> title direkt aus Joplins SQLite-Datenbank (Tabelle notes)."""
    id_map = {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = con.execute("SELECT id, title FROM notes")
        for note_id, title in cur.fetchall():
            id_map[note_id] = title
    finally:
        con.close()
    return id_map


def convert_file(md_file: Path, id_map: dict, unresolved: list) -> str:
    text = md_file.read_text(encoding="utf-8", errors="ignore")

    def replace_note_link(m):
        link_text, note_id = m.group(1), m.group(2)
        if note_id in id_map:
            target = id_map[note_id]
        else:
            target = link_text  # Fallback: sichtbarer Linktext
            unresolved.append((str(md_file), note_id, link_text))
        # falls Linktext == Titel, reicht [[Titel]]; sonst Alias-Syntax nutzen
        if target == link_text:
            return f'[[{target}]]'
        return f'[[{target}|{link_text}]]'

    return NOTE_LINK_RE.sub(replace_note_link, text)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("export_dir", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--joplin-db", type=Path, default=None,
                     help="Pfad zu Joplins database.sqlite für zuverlässige ID-Auflösung")
    args = ap.parse_args()

    export_dir = args.export_dir.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    id_map = {}
    if args.joplin_db:
        print(f"Lese Notiz-IDs aus {args.joplin_db} …")
        id_map = build_id_to_title_map_from_db(args.joplin_db.resolve())
        print(f"  {len(id_map)} Notizen in der DB gefunden.")
    else:
        print("Kein --joplin-db angegeben, nutze Linktext als Fallback für interne Links.")

    unresolved = []
    count = 0
    for md_file in export_dir.rglob("*.md"):
        rel = md_file.relative_to(export_dir)
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        converted = convert_file(md_file, id_map, unresolved)
        target.write_text(converted, encoding="utf-8")
        count += 1

    if (export_dir / "_resources").exists():
        shutil.copytree(export_dir / "_resources", out_dir / "_resources", dirs_exist_ok=True)
        print("_resources kopiert.")

    print(f"Fertig: {count} Notizen konvertiert nach {out_dir}")
    if unresolved:
        print(f"\n{len(unresolved)} interne Links konnten nicht per DB aufgelöst werden "
              f"(Linktext wurde als Fallback verwendet). Beispiele:")
        for path, note_id, link_text in unresolved[:10]:
            print(f"  {path}: :/{note_id} -> '{link_text}'")


if __name__ == "__main__":
    main()

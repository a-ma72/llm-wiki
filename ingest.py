#!/usr/bin/env python3
"""
Kompiliert Rohnotizen aus sources/ mittels eines lokalen Ollama-Modells
in interlinkte Seiten unter wiki/.

- Deterministisch: Dateien schreiben, Index pflegen, Wiederholungen vermeiden.
- Das LLM liefert NUR strukturierte JSON-Daten (via Ollama format=json),
  es schreibt nie direkt eine ganze Wiki-Seite.
- Idempotent: bereits verarbeitete Quellen (per Inhalts-Hash) werden übersprungen,
  sodass du das Skript nach neuen Notizen einfach erneut laufen lassen kannst.

Nutzung:
    python ingest.py /pfad/zum/vault --model llama3.1:8b

Voraussetzung: `ollama serve` läuft lokal (Standard: http://localhost:11434).
"""

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

DEFAULT_OLLAMA_HOST = "http://localhost:11434"


def slugify_filename(title: str) -> str:
    # nur Dateisystem-unzulässige Zeichen entfernen, Titel selbst bleibt lesbar
    return re.sub(r'[\\/:*?"<>|]', "", title).strip()


def load_state(state_file: Path) -> dict:
    if state_file.exists():
        return json.loads(state_file.read_text(encoding="utf-8"))
    return {}


def save_state(state_file: Path, state: dict):
    state_file.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def existing_wiki_titles(wiki_dir: Path) -> list:
    return sorted(p.stem for p in wiki_dir.glob("*.md"))


def call_ollama(host: str, model: str, num_ctx: int, schema_prompt: str, note_title: str,
                 note_text: str, existing_titles: list) -> dict:
    titles_block = "\n".join(f"- {t}" for t in existing_titles) or "(noch keine Seiten vorhanden)"
    user_msg = (
        f"Bereits existierende Wiki-Seiten:\n{titles_block}\n\n"
        # 64k-Kontext erlaubt, den vollen Notiztext mitzugeben statt hart abzuschneiden;
        # 20000 Zeichen (~5-6k Tokens) als Sicherheitsgrenze für Ausreißer-Notizen
        f"---\nQuellnotiz-Titel: {note_title}\n\nInhalt:\n{note_text[:20000]}"
    )
    payload = {
        "model": model,
        "format": "json",
        # num_ctx MUSS explizit gesetzt werden - Ollamas Default ist 2048,
        # unabhängig davon, wie groß der Kontext des Modells eigentlich ist.
        "options": {"temperature": 0.2, "num_ctx": num_ctx},
        "stream": False,
        "messages": [
            {"role": "system", "content": schema_prompt},
            {"role": "user", "content": user_msg},
        ],
    }
    req = urllib.request.Request(
        f"{host.rstrip('/')}/api/chat", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    content = body["message"]["content"]
    return json.loads(content)  # kann bei kleinen Modellen gelegentlich scheitern -> siehe except in main()


def append_to_wiki_page(wiki_dir: Path, title: str, note: str, source_title: str,
                         source_relpath: str, is_new: bool):
    fname = slugify_filename(title) + ".md"
    page_path = wiki_dir / fname
    if is_new and not page_path.exists():
        page_path.write_text(f"# {title}\n\n## Aus Quellen\n", encoding="utf-8")
    elif not page_path.exists():
        # existierte laut Titel-Liste, aber Datei fehlt -> trotzdem neu anlegen
        page_path.write_text(f"# {title}\n\n## Aus Quellen\n", encoding="utf-8")

    entry = f"- {note} (aus [[{source_title}]])\n"
    with page_path.open("a", encoding="utf-8") as f:
        f.write(entry)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vault", type=Path, help="Vault-Root mit sources/ und wiki/")
    ap.add_argument("--model", default="llama3.1:8b")
    ap.add_argument("--host", default=DEFAULT_OLLAMA_HOST,
                     help="z.B. http://localhost:11434 oder http://localhost:8080")
    ap.add_argument("--num-ctx", type=int, default=8192,
                     help="Kontextfenster für Ollama; Default in Ollama ist sonst nur 2048")
    ap.add_argument("--schema", type=Path, default=Path(__file__).parent / "SCHEMA.md")
    args = ap.parse_args()

    vault = args.vault.resolve()
    sources_dir = vault / "sources"
    wiki_dir = vault / "wiki"
    wiki_dir.mkdir(exist_ok=True)
    state_file = vault / ".ingest_state.json"

    if not sources_dir.exists():
        sys.exit(f"sources/ nicht gefunden unter {sources_dir}")

    schema_prompt = args.schema.read_text(encoding="utf-8")
    state = load_state(state_file)

    md_files = sorted(sources_dir.rglob("*.md"))
    print(f"{len(md_files)} Quellnotizen gefunden.")

    processed, skipped, failed = 0, 0, 0
    for md_file in md_files:
        rel = str(md_file.relative_to(vault))
        text = md_file.read_text(encoding="utf-8", errors="ignore")
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

        if state.get(rel) == content_hash:
            skipped += 1
            continue

        # groben Titel aus Frontmatter oder Dateiname ziehen
        m = re.search(r'^title:\s*(.+)$', text, re.MULTILINE)
        note_title = m.group(1).strip() if m else md_file.stem
        body = re.sub(r'^---.*?---\s*', '', text, flags=re.DOTALL)

        titles = existing_wiki_titles(wiki_dir)
        try:
            result = call_ollama(args.host, args.model, args.num_ctx, schema_prompt,
                                  note_title, body, titles)
            for concept in result.get("concepts", []):
                title = concept.get("title", "").strip()
                note = concept.get("note", "").strip()
                if not title or not note:
                    continue
                is_new = title not in titles
                append_to_wiki_page(wiki_dir, title, note, note_title, rel, is_new)
                if is_new:
                    titles.append(title)
            state[rel] = content_hash
            processed += 1
            print(f"  ✓ {note_title} -> {len(result.get('concepts', []))} Konzepte")
        except Exception as e:
            failed += 1
            print(f"  ✗ {note_title}: {e}")

        # Zwischenstand speichern, damit ein Abbruch nicht alles verliert
        save_state(state_file, state)

    print(f"\nFertig. Verarbeitet: {processed}, übersprungen (unverändert): {skipped}, fehlgeschlagen: {failed}")
    if failed:
        print("Fehlgeschlagene Notizen einfach erneut laufen lassen (Skript ist idempotent).")


if __name__ == "__main__":
    main()

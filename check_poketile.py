
import json
import os
import re
import sys
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

URL = "https://poketile.com/"
STATE_FILE = Path("state.json")
WEBHOOK = os.environ["DISCORD_WEBHOOK"]

DATE_PATTERN = (
    r"\d{1,2}\s+de\s+[a-záéíóú]+\s+de\s+\d{4}"
    r"|\d{1,2}\s+[a-záéíóú]+\s+\d{4}"
)

# Reconoce v86, v1.0, v1.10, etc.
META_PATTERN = re.compile(
    rf"^(?P<title>.*?)\bv(?P<version>\d+(?:\.\d+)*)"
    rf"\s*[·|—-]\s*(?P<date>{DATE_PATTERN})\s*$",
    re.IGNORECASE
)


def version_key(version):
    """
    Versiones antiguas: v86, v99.
    Versiones nuevas: v1.0, v1.1, v1.10.
    La nueva numeración comienza después de la antigua.
    """
    parts = tuple(int(x) for x in str(version).split("."))

    if len(parts) == 1 and parts[0] >= 10:
        return (0, parts[0], 0, 0, 0)

    return (1, *parts, 0, 0, 0)[:5]


def read_updates():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="es-ES")

        try:
            page.goto(
                URL,
                wait_until="domcontentloaded",
                timeout=90000
            )

            page.wait_for_timeout(5000)

            # Nuevo selector confirmado mediante el HTML.
            button = page.locator("#btnNews")

            if button.count() == 0:
                raise RuntimeError(
                    "No encuentro el botón #btnNews."
                )

            button.click(timeout=10000)
            page.wait_for_timeout(2000)

            body = page.locator("body").inner_text(
                timeout=15000
            )

        finally:
            browser.close()

    marker = body.lower().rfind("novedades")

    if marker < 0:
        raise RuntimeError(
            "No encuentro el apartado de Novedades."
        )

    notes = body[marker + len("novedades"):].strip()

    for stop_text in (
        "Tienes ideas o dudas",
        "Únete al Discord",
        "\nCerrar"
    ):
        pos = notes.lower().find(stop_text.lower())

        if pos >= 0:
            notes = notes[:pos].strip()

    notes = re.sub(r"\n{3,}", "\n\n", notes).strip()

    # Buscar encabezados línea por línea.
    lines = notes.splitlines(keepends=True)

    headings = []
    offset = 0

    for index, line in enumerate(lines):
        clean = line.strip()
        match = META_PATTERN.match(clean)

        if match:
            title = match.group("title").strip()
            heading_start = offset

            # En V1.0 el título puede estar en la línea anterior.
            if not title and index > 0:
                previous_line = lines[index - 1].strip()

                if previous_line and not previous_line.startswith("•"):
                    title = previous_line
                    heading_start = (
                        offset - len(lines[index - 1])
                    )

            if not title:
                title = f"PokéTile v{match.group('version')}"

            headings.append({
                "start": heading_start,
                "end": offset + len(line),
                "version": match.group("version"),
                "title": title,
                "date": match.group("date")
            })

        offset += len(line)

    if not headings:
        raise RuntimeError(
            "No he podido reconocer los encabezados de "
            "las novedades. No publicaré contenido incompleto.\n"
            f"Texto encontrado:\n{notes[:1500]}"
        )

    updates = []

    for index, heading in enumerate(headings):
        end = (
            headings[index + 1]["start"]
            if index + 1 < len(headings)
            else len(notes)
        )

        description = notes[heading["end"]:end].strip()

        description = re.sub(
            r"^[\s·|—-]+", "", description
        ).strip()

        description = re.sub(
            r"\n{3,}", "\n\n", description
        ).strip()

        if len(description) < 10:
            raise RuntimeError(
                f"Contenido incompleto en v{heading['version']}."
            )

        updates.append({
            "version": heading["version"],
            "title": heading["title"],
            "date": heading["date"],
            "notes": description
        })

    # Eliminar duplicados y ordenar correctamente.
    unique = {
        version_key(item["version"]): item
        for item in updates
    }

    updates = sorted(
        unique.values(),
        key=lambda x: version_key(x["version"])
    )

    return updates


def send_discord(update):
    version = update["version"]
    title = update["title"]
    date = update["date"]
    notes = update["notes"]

    chunks = [
        notes[i:i + 3900]
        for i in range(0, len(notes), 3900)
    ]

    for index, chunk in enumerate(chunks, start=1):
        embed_title = (
            f"✨ PokéTile v{version} · {title}"
            if index == 1
            else f"✨ PokéTile v{version} · continuación"
        )

        payload = {
            "username": "PokéTile Updates",
            "embeds": [{
                "title": embed_title[:256],
                "url": URL,
                "description": chunk,
                "color": 0x5865F2,
                "footer": {
                    "text": (
                        f"{date} · Novedades oficiales de PokéTile"
                    )
                }
            }]
        }

        response = requests.post(
            WEBHOOK,
            json=payload,
            timeout=30
        )

        response.raise_for_status()

    print(f"Publicado correctamente PokéTile v{version}.")


def main():
    updates = read_updates()

    state = {}

    if STATE_FILE.exists():
        try:
            state = json.loads(
                STATE_FILE.read_text(encoding="utf-8")
            )
        except Exception:
            raise RuntimeError(
                "No puedo leer state.json. No modificaré el estado."
            )

    previous = state.get("version")

    if previous is None:
        latest = updates[-1]["version"]

        print(
            f"Primera ejecución: guardo v{latest} "
            "como referencia sin publicar versiones antiguas."
        )

    else:
        previous_key = version_key(previous)

        new_updates = [
            item for item in updates
            if version_key(item["version"]) > previous_key
        ]

        if not new_updates:
            print(
                f"Sin novedades. Última versión conocida: v{previous}."
            )

        else:
            print(
                f"Detectadas {len(new_updates)} versiones nuevas."
            )

            for update in new_updates:
                send_discord(update)

    latest = updates[-1]["version"]

    STATE_FILE.write_text(
        json.dumps(
            {"version": latest},
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise


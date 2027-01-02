import datetime
import glob
import os
import re
import sys
from bs4 import BeautifulSoup

# Reconfigurar salida estándar para soportar caracteres unicode en consolas de Windows
try:
    sys.stdout.reconfigure(encoding='utf-8')
except AttributeError:
    pass

from monitor_core import (
    BASE_DIR,
    fetch_bgg_id,
    fetch_details,
    get_db_connection,
    init_db,
    save_deal,
    update_last_run,
)

SITE_NAME = "Buscalibre"
SOURCE_TAG = "buscalibre_osprey"
DEFAULT_HTML_DIR = os.path.join(BASE_DIR, "buscalibre_html")

# ISBNs verificados de juegos de mesa y expansiones de Osprey Games en Buscalibre
# (excluye juegos de rol y manuales/suplementos de wargames con miniaturas).
OSPREY_BOARDGAME_ISBNS = {
    "9781472860071",  # Ayar: Children of the Sun
    "9781472861894",  # Battalion: War of the Ancients
    "9781472844842",  # Brian Boru: High King of Ireland
    "9781472872111",  # Crab Rage!
    "9781472850072",  # Crescent Moon
    "9781472830654",  # Cryptid
    "9781472850300",  # Cryptid: Urban Legends
    "9781472837974",  # Embers of Memory: A Throne of Glass Game (ed. 01)
    "9781472841094",  # Embers of Memory: A Throne of Glass Game (otra ed.)
    "9781472817730",  # Escape from the Aliens in Outer Space
    "9781472869883",  # Flip Pick Towers
    "9781472869791",  # General Orders: Sengoku Jidai
    "9781472859860",  # General Orders: World War II
    "9781472844743",  # Imperium: Classics
    "9781472858368",  # Imperium: Horizons
    "9781472844750",  # Imperium: Legends
    "9781472846143",  # Inkling
    "9781472835178",  # Jonathan Strange & Mr Norrell: A Board Game of English Magic
    "9781472867353",  # Katmai: The Bears of Brooks River
    "9781472841100",  # Letterpress
    "9781472867186",  # Line of Fire: Burnt Moon: An Undaunted 2200 Game
    "9781472815033",  # Odin's Ravens
    "9781472868787",  # Ofrenda
    "9781472871763",  # Rattlesnake
    "9781472857040",  # Sankoré: The Pride of Mansa Musa
    "9781472836601",  # The King is Dead: Second Edition
    "9781472824165",  # The Lost Expedition
    "9781472870803",  # Threaded: A Game of Needles and Points
    "9781472871015",  # Undaunted 2200: Revolution
    "9781472855510",  # Undaunted: Battle of Britain
    "9781472862846",  # Undaunted: Callisto
    "9781472834706",  # Undaunted: Normandy
    "9781472863058",  # Undaunted: Reinforcements: Revised Edition (exp.)
    "9781472852670",  # Undaunted: Stalingrad
    "9781472873774",  # Upland and Prairie
    "9781472842428",  # Village Green
    "9781472853967",  # Village Rails
    "9781472858740",  # War Story: Occupied France
    "9781472826954",  # Wildlands: Four-Player Core Set
    "9781472836182",  # Wildlands: Map Pack 1 (exp.)
    "9781472841117",  # Wildlands: Map Pack 2 (exp.)
    "9781472841551",  # Wildlands: The Ancients (exp.)
}

# Palabras clave que indican juegos de rol o reglamentos/suplementos de wargames
OSPREY_EXCLUDE_KEYWORDS = [
    "roleplaying",
    "osprey roleplaying",
    "osprey wargames",
    "wargame",
    "wargaming",
    "skirmish",
    "bolt action",
    "frostgrave",
    "stargrave",
    "silver bayonet",
    "oathmark",
    "konflikt",
    "dracula's america",
    "gaslands",
    "rampant",
    "billion suns",
    "burrows & badgers",
    "warriors of athena",
    "tiny games for kids",
]

OSPREY_EXPANSION_KEYWORDS = [
    "expansion",
    "map pack",
    "reinforcements",
    "wildlands: the ancients",
]


def clean_buscalibre_title(raw_title):
    """Limpia sufijos de idioma y prefijos editoriales redundantes."""
    name = raw_title.strip()
    name = re.sub(r"\s*\(en\s+Ingl[eé]s\)\s*$", "", name, flags=re.I)
    name = re.sub(r"\s*\(en\s+Espa[nñ]ol\)\s*$", "", name, flags=re.I)
    name = re.sub(r"^Osprey Games\s+", "", name, flags=re.I)
    name = re.sub(r"^Osprey\s+(?=(Imperium|Wildlands|Inkling)\b)", "", name, flags=re.I)
    return " ".join(name.split())


def is_osprey_boardgame(isbn, title, meta):
    """Determina si un item de Osprey Games en Buscalibre es un juego de mesa."""
    if isbn and isbn in OSPREY_BOARDGAME_ISBNS:
        return True

    title_l = title.lower()
    meta_l = meta.lower()

    if any(kw in title_l for kw in OSPREY_EXCLUDE_KEYWORDS):
        return False

    # Nuevos juegos de mesa suelen venir etiquetados como Juego, Game o Cartas
    if any(tag in meta_l for tag in ["juego", "game", "cartas"]):
        if "tapa blanda" in meta_l or "tapa dura" in meta_l:
            return False
        return True

    return False


def parse_html_files(html_dir):
    """Lee todos los .html/.htm de Buscalibre en html_dir y devuelve los productos únicos."""
    files = sorted(
        glob.glob(os.path.join(html_dir, "*.html"))
        + glob.glob(os.path.join(html_dir, "*.htm"))
    )
    if not files:
        print(f"[BUSCALIBRE] No se encontraron archivos HTML en: {html_dir}")
        return []

    seen_ids = set()
    items = []

    for fpath in files:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                soup = BeautifulSoup(f.read(), "lxml")
        except Exception as e:
            print(f"[BUSCALIBRE] Error leyendo {fpath}: {e}")
            continue

        cards = soup.select(".box-producto")
        if not cards:
            continue

        print(f"[BUSCALIBRE] Leyendo {os.path.basename(fpath)} ({len(cards)} items)...")
        for c in cards:
            pid = c.get("data-id_producto", "").strip()
            if pid and pid in seen_ids:
                continue
            if pid:
                seen_ids.add(pid)

            isbn = c.get("data-isbn", "").strip()
            a_tag = c.find("a", href=True)
            href = a_tag["href"].strip() if a_tag else ""
            if href.startswith("/"):
                href = "https://www.buscalibre.com.ar" + href

            title_el = c.select_one("h3.nombre")
            raw_title = title_el.get_text(" ", strip=True) if title_el else ""
            if not raw_title or not href:
                continue

            autores = c.select("div.autor")
            meta = autores[1].get_text(" ", strip=True) if len(autores) > 1 else ""

            precio_el = c.select_one(".box-precios strong")
            antes_el = c.select_one(".precio-antes del")
            p_new = precio_el.get_text(" ", strip=True) if precio_el else "$ 0"
            p_old = antes_el.get_text(" ", strip=True) if antes_el else p_new

            img_el = c.select_one(".imagen img")
            img_url = ""
            if img_el:
                img_url = img_el.get("data-src") or img_el.get("src") or ""

            if not is_osprey_boardgame(isbn, raw_title, meta):
                continue

            name = clean_buscalibre_title(raw_title)
            is_exp = any(kw in raw_title.lower() for kw in OSPREY_EXPANSION_KEYWORDS)

            items.append({
                "id": pid,
                "isbn": isbn,
                "name": name,
                "raw_title": raw_title,
                "price": p_new,
                "old_price": p_old,
                "url": href,
                "img_url": img_url,
                "is_expansion": is_exp,
            })

    return items


def scrape_buscalibre(html_dir=DEFAULT_HTML_DIR, dry_run=False):
    """Procesa HTML guardados de Buscalibre (Osprey Games) y los guarda en bgg_cache.db.

    Nota: Buscalibre usa AWS WAF (`x-amzn-waf-action: challenge`), por lo que este
    scraper procesa páginas guardadas manualmente desde el navegador (`Ctrl+S` -> solo HTML)
    para evitar bloqueos y respetar las protecciones del sitio.
    """
    print(f"\n[BUSCALIBRE] Iniciando procesamiento desde: {html_dir}")
    if not os.path.isdir(html_dir):
        print(f"[BUSCALIBRE] Carpeta no encontrada: {html_dir}")
        print(f"[BUSCALIBRE] Guardá las páginas HTML en '{DEFAULT_HTML_DIR}' o pasá la ruta por argumento.")
        return

    items = parse_html_files(html_dir)
    print(f"[BUSCALIBRE] Juegos de mesa filtrados: {len(items)}")

    if dry_run:
        for i, it in enumerate(items, 1):
            exp_txt = " [EXPA]" if it["is_expansion"] else ""
            print(f"  {i:2d}. {it['name']}{exp_txt} | {it['price']} (antes {it['old_price']}) | ISBN {it['isbn']}")
        return

    if not items:
        print("[BUSCALIBRE] No hay items para guardar.")
        return

    today = datetime.date.today().isoformat()
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "DELETE FROM deals WHERE date_found=? AND deal_source=?",
                (today, SOURCE_TAG),
            )
    finally:
        conn.close()

    for it in items:
        name = it["name"]
        u = it["url"]
        p_new = it["price"]
        p_old = it["old_price"]
        img_url = it["img_url"]
        is_exp = it["is_expansion"]

        print(f"   [ITEM] [BUSCALIBRE] Procesando: {name} ({p_new})")

        # Mapeo BGG con cache local (mismo patrón que scraper_zatu.py)
        id_b = None
        conf = 0
        is_final = False

        conn_c = get_db_connection()
        try:
            m_res = conn_c.execute(
                "SELECT bgg_id, confidence, candidate_id FROM bgg_mapping WHERE item_name = ?",
                (name,),
            ).fetchone()
            if m_res:
                bid_c, conf_c, cand_c = m_res
                if bid_c in ["WAITING", "IGNORED"] or conf_c == 100:
                    id_b, conf = bid_c, conf_c
                    is_final = True
                elif str(bid_c).isdigit():
                    g_res = conn_c.execute(
                        "SELECT bgg_id FROM games WHERE bgg_id = ?", (bid_c,)
                    ).fetchone()
                    if g_res:
                        id_b, conf = bid_c, conf_c
                elif cand_c:
                    id_b, conf = (cand_c, conf_c)
        finally:
            conn_c.close()

        if not id_b and not is_final:
            id_b, conf = fetch_bgg_id(name, u, source=SOURCE_TAG)
            if id_b and str(id_b).isdigit() and conf >= 95:
                fetch_details(id_b)

        if not is_final:
            if id_b in ["WAITING", "IGNORED"]:
                final_id = id_b
            else:
                final_id = id_b if (conf >= 95 and str(id_b).isdigit()) else "N/A"

            cand_id = id_b if (conf < 95 and str(id_b).isdigit()) else None

            conn_u = get_db_connection()
            try:
                with conn_u:
                    conn_u.execute(
                        "INSERT OR REPLACE INTO bgg_mapping (item_name, bgg_id, confidence, last_search, candidate_id) VALUES (?,?,?,?,?)",
                        (name, final_id, conf, today, cand_id),
                    )
            finally:
                conn_u.close()
            id_b = final_id

        if id_b in ["IGNORED", "WAITING"]:
            continue

        conn = get_db_connection()
        try:
            with conn:
                save_deal(conn, name, p_new, p_old, u, False, is_exp, SOURCE_TAG, "", img_url)

                if id_b and str(id_b).isdigit() and not conn.execute(
                    "SELECT bgg_id FROM games WHERE bgg_id=?", (id_b,)
                ).fetchone():
                    rat, rnk, gt, l_dep, o_name, wgt, minp, maxp, bestp = fetch_details(id_b)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO games (bgg_id, name, rating, rank, type, last_updated, language_dependency, original_name, weight, min_players, max_players, best_players)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (id_b, name, rat, rnk, gt, today, l_dep, o_name, wgt, minp, maxp, bestp),
                    )
        finally:
            conn.close()

    update_last_run(SOURCE_TAG)
    print(f"[BUSCALIBRE] Finalizado. Guardados {len(items)} juegos de mesa en {SOURCE_TAG}.")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    dry = "--dry-run" in sys.argv[1:]
    target_dir = args[0] if args else DEFAULT_HTML_DIR
    scrape_buscalibre(target_dir, dry_run=dry)

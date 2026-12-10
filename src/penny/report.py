"""État de la mémoire et diagnostic anonymisé.

`diag` est le SEUL rapport que l'utilisateur peut transmettre à une IA externe (Claude) :
il ne contient que des compteurs, des extensions, des codes d'erreur et des durées —
jamais de nom de fichier, de chemin, de titre ni de contenu.
"""
from __future__ import annotations

import platform
import sqlite3

from . import __version__

STATE_LABELS = {
    "indexed": "analysés",
    "no_text": "sans texte (scan ou photo, en attente d'OCR)",
    "skipped": "ignorés",
    "error": "en erreur",
    "listed": "en attente",
    "downloaded": "en cours (téléchargés)",
    "extracted": "en cours (texte extrait)",
    "carded": "en cours (fiche faite)",
    None: "en attente",
}
REASON_LABELS = {
    "format_non_pris_en_charge": "format non pris en charge",
    "trop_volumineux": "trop volumineux",
    "docling_absent": "extracteur absent",
    "image": "image",
    "sans_texte": "PDF sans texte",
    "photo_sans_texte": "photo (OCR v1 : pas de texte, sera retentée)",
    "ocr_sans_texte": "PDF scanné illisible par l'OCR v1 (sera retenté)",
    "photo_vide": "photo (OCR : pas de texte)",
    "ocr_vide": "PDF scanné illisible par l'OCR",
    "ocr_indisponible_hors_mac": "OCR indisponible sur cette machine",
    "conversion_heic_impossible": "photo HEIC non convertible",
}


def state_counts(conn: sqlite3.Connection, root: str | None = None) -> list[sqlite3.Row]:
    """États de traitement des fichiers des dossiers à analyser."""
    where = "WHERE i.gone = 0 AND i.scope = 'analyser'" + (" AND i.root = ?" if root else "")
    return conn.execute(
        f"""SELECT i.root,
                   CASE WHEN p.hash = i.hash THEN p.state END AS state,
                   CASE WHEN p.hash = i.hash THEN p.reason END AS reason,
                   COUNT(*) AS n
            FROM items i LEFT JOIN processing p ON p.item_id = i.id {where}
            GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""", [root] if root else []).fetchall()


SCOPE_LABELS = {"analyser": "à analyser", "inventaire": "inventaire seul", "a_decider": "à décider",
                "ignorer": "ignorés"}


def status_text(conn: sqlite3.Connection, root: str | None = None) -> str:
    roots = [r[0] for r in conn.execute(
        "SELECT DISTINCT root FROM items" + (" WHERE root = ?" if root else "") + " ORDER BY root",
        [root] if root else [])]
    if not roots:
        return "Aucun dossier analysé. Lancer : penny scan \"<dossier>\""
    lines = []
    for current in roots:
        listed, gone = conn.execute(
            "SELECT SUM(gone = 0), SUM(gone = 1) FROM items WHERE root = ?", (current,)).fetchone()
        lines.append(f"« {current} » : {listed or 0} fichiers listés"
                     + (f", {gone} disparus de OneDrive" if gone else ""))
        scopes = {r[0]: r[1] for r in conn.execute(
            "SELECT scope, COUNT(*) FROM items WHERE root = ? AND gone = 0 GROUP BY scope", (current,))}
        lines.append("  Décisions : " + ", ".join(
            f"{scopes[k]} {SCOPE_LABELS[k]}" for k in ("analyser", "inventaire", "a_decider", "ignorer") if scopes.get(k)))
        if scopes.get("a_decider"):
            lines.append(f"  → {scopes['a_decider']} fichiers dans des dossiers à décider : "
                         f"penny dossiers \"{current}\"")
        rows = [r for r in state_counts(conn, current)]
        if rows:
            lines.append("  Dossiers à analyser :")
        for r in rows:
            label = STATE_LABELS.get(r["state"], r["state"])
            reason = (f" — {REASON_LABELS.get(r['reason'], r['reason'])}"
                      if r["reason"] and r["state"] in ("skipped", "error", "no_text") else "")
            lines.append(f"    {r['n']:>6}  {label}{reason}")
    return "\n".join(lines)


def _count(conn: sqlite3.Connection, table: str, where: str = "") -> int:
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0]
    except sqlite3.OperationalError:
        return 0


def diag_text(conn: sqlite3.Connection, llm_model: str, embed_model: str) -> str:
    """Rapport anonymisé : compteurs uniquement."""
    out = [f"Penny {__version__} — {platform.system()} {platform.machine()}",
           f"Modèles : génération {llm_model}, vecteurs {embed_model}",
           f"Dossiers analysés : {conn.execute('SELECT COUNT(DISTINCT root) FROM items').fetchone()[0]}",
           f"Passages sans vecteur (refusés par le modèle de vecteurs, trouvables par les mots) : "
           f"{_count(conn, 'chunks', "WHERE model = 'aucun'")}",
           f"Déclarations de l'utilisateur : {_count(conn, 'people')} personne(s), "
           f"{_count(conn, 'facts', 'WHERE replaced_by IS NULL')} fait(s) en vigueur",
           f"Échéances : {_count(conn, 'deadline_scans')} document(s) examiné(s), "
           f"{_count(conn, 'deadlines')} échéance(s), {_count(conn, 'deadline_feedback')} correction(s)",
           "Fichiers par état :"]
    for r in conn.execute(
            """SELECT CASE WHEN p.hash = i.hash THEN p.state ELSE 'listed' END AS state,
                      CASE WHEN p.hash = i.hash THEN p.reason END AS reason, COUNT(*) AS n
               FROM items i LEFT JOIN processing p ON p.item_id = i.id WHERE i.gone = 0
               GROUP BY 1, 2 ORDER BY 3 DESC"""):
        out.append(f"    {r['n']:>6}  {r['state']}" + (f" ({r['reason']})" if r["reason"] else ""))
    for state, label in (("skipped", "Ignorés par extension et raison :"), ("error", "Erreurs par extension et type :"),
                         ("no_text", "Sans texte par extension :")):
        rows = conn.execute(
            """SELECT i.ext, p.reason, COUNT(*) AS n FROM items i JOIN processing p ON p.item_id = i.id
               WHERE i.gone = 0 AND p.hash = i.hash AND p.state = ? GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20""",
            (state,)).fetchall()
        if rows:
            out.append(label)
            out += [f"    {r['n']:>6}  {r['ext'] or '(aucune)'}  {r['reason'] or ''}" for r in rows]
    out.append("Extensions (fichiers présents) :")
    for r in conn.execute("SELECT ext, COUNT(*) AS n FROM items WHERE gone = 0 GROUP BY ext ORDER BY n DESC LIMIT 15"):
        out.append(f"    {r['n']:>6}  {r['ext'] or '(aucune)'}")
    hashes = conn.execute(
        "SELECT substr(hash, 1, instr(hash, ':') - 1) AS kind, COUNT(*) AS n FROM items GROUP BY kind").fetchall()
    out.append("Empreintes : " + ", ".join(f"{r['kind']} {r['n']}" for r in hashes))
    out.append("Durées moyennes par étape (s) :")
    for r in conn.execute("SELECT step, COUNT(*) AS n, AVG(seconds) AS avg, MAX(seconds) AS mx FROM timings GROUP BY step"):
        out.append(f"    {r['step']:<9} n={r['n']:<6} moyenne={r['avg']:.1f} max={r['mx']:.1f}")
    out.append(f"Passages indexés : {conn.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]}")
    from .decisions import human_size
    from .duplicates import all_groups, summary
    stats = summary(all_groups(conn))
    out.append("Doublons : " + (", ".join(f"{k} {n} groupes / {f} fichiers / {human_size(w)} en trop"
                                          for k, (n, f, w) in stats.items()) or "aucun"))
    return "\n".join(out)

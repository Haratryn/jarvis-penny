"""Faits déclarés par l'utilisateur : « Mon club de basket est X », « Mon assureur auto est Y ».

Couche « corrections et décisions de l'utilisateur » : ces faits sont DÉCLARÉS, datés, prioritaires
sur les déductions tirées des documents, et indépendants du moteur (le texte est la référence, le
vecteur n'est qu'un dérivé recalculable). Un fait remplacé est gardé avec sa date (historique) ;
« oublier » l'efface vraiment (droit à l'oubli)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from .people import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id          INTEGER PRIMARY KEY,
    text        TEXT NOT NULL,     -- tel que dit par l'utilisateur
    declared_at TEXT NOT NULL,
    replaced_by INTEGER REFERENCES facts(id),  -- NULL = en vigueur
    embedding   BLOB               -- dérivé (bge-m3), recalculé s'il manque
);
"""

MIN_SIMILARITY = 0.45     # fait jugé lié à la question (bge-m3, cosinus) — supposé, à ajuster
SAME_SUBJECT = 0.80       # nouveau fait probablement sur le même sujet qu'un ancien — supposé
MAX_FACTS = 3
STOPWORDS = set("""le la les un une des de du d l et ou a au aux en est sont mon ma mes ton ta tes son sa
ses notre nos votre vos leur leurs je tu il elle on nous vous ils elles me te se qui que quoi quel quelle
quels quelles dont ce cet cette ces pour par sur dans avec sans pas ne plus quand comment combien
ou y""".split())


@dataclass
class Fact:
    id: int
    text: str
    declared_at: str
    replaced_by: int | None = None

    def date(self) -> str:
        return datetime.fromisoformat(self.declared_at).strftime("%d/%m/%Y")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _rows(conn, where: str = "", args=()) -> list[sqlite3.Row]:
    try:
        return conn.execute(f"SELECT id, text, declared_at, replaced_by, embedding FROM facts {where} "
                            "ORDER BY id", args).fetchall()
    except sqlite3.OperationalError:  # base antérieure ouverte en lecture seule
        return []


def current(conn) -> list[Fact]:
    return [Fact(r[0], r[1], r[2], r[3]) for r in _rows(conn, "WHERE replaced_by IS NULL")]


def history(conn) -> list[Fact]:
    return [Fact(r[0], r[1], r[2], r[3]) for r in _rows(conn, "WHERE replaced_by IS NOT NULL")]


def _embed(llm, text: str) -> bytes | None:
    if llm is None:
        return None
    try:
        return np.asarray(llm.embed([text])[0], dtype=np.float32).tobytes()
    except Exception:  # modèles indisponibles : le vecteur sera calculé plus tard
        return None


def same_subject(conn, llm, text: str) -> list[Fact]:
    """Faits en vigueur probablement sur le même sujet (à proposer au remplacement)."""
    vec = _embed(llm, text)
    out = []
    for r in _rows(conn, "WHERE replaced_by IS NULL"):
        sim = (float(np.frombuffer(vec, np.float32) @ np.frombuffer(r[4], np.float32))
               if vec is not None and r[4] is not None else 0.0)
        if sim >= SAME_SUBJECT or _overlap(text, r[1]) >= 2:  # la question est posée, rien n'est imposé
            out.append(Fact(r[0], r[1], r[2]))
    return out


def declare(conn, llm, text: str, replaces: list[int] = ()) -> Fact:
    text = " ".join(text.split())
    if len(text) < 5:
        raise ValueError("fait trop court")
    cur = conn.execute("INSERT INTO facts(text, declared_at, embedding) VALUES (?,?,?)",
                       (text, now(), _embed(llm, text)))
    for old in replaces:
        conn.execute("UPDATE facts SET replaced_by = ? WHERE id = ? AND replaced_by IS NULL",
                     (cur.lastrowid, old))
    conn.commit()
    return Fact(cur.lastrowid, text, now())


def forget(conn, fact_id: int) -> bool:
    """Effacement réel du fait et de ses versions antérieures (droit à l'oubli)."""
    if not conn.execute("SELECT 1 FROM facts WHERE id = ?", (fact_id,)).fetchone():
        return False
    ids, todo = set(), [fact_id]
    while todo:
        i = todo.pop()
        if i not in ids:
            ids.add(i)
            todo += [r[0] for r in conn.execute("SELECT id FROM facts WHERE replaced_by = ?", (i,))]
    conn.executemany("DELETE FROM facts WHERE id = ?", [(i,) for i in ids])
    conn.commit()
    return True


def _words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if w not in STOPWORDS and len(w) > 2}


def _overlap(a: str, b: str) -> int:
    return len(_words(a) & _words(b))


def relevant(conn, question: str, qvec: np.ndarray | None, llm=None) -> list[Fact]:
    """Faits en vigueur liés à la question : similarité des vecteurs, ou mots en commun."""
    scored = []
    for r in _rows(conn, "WHERE replaced_by IS NULL"):
        emb = r[4]
        if emb is None and llm is not None:  # calculé à la première occasion
            emb = _embed(llm, r[1])
            if emb is not None:
                try:
                    conn.execute("UPDATE facts SET embedding = ? WHERE id = ?", (emb, r[0]))
                    conn.commit()
                except sqlite3.OperationalError:  # base ouverte en lecture seule
                    pass
        sim = float(qvec @ np.frombuffer(emb, np.float32)) if (qvec is not None and emb is not None) else 0.0
        if sim >= MIN_SIMILARITY or _overlap(question, r[1]) >= 2:
            scored.append((max(sim, 0.01 * _overlap(question, r[1])), Fact(r[0], r[1], r[2])))
    scored.sort(key=lambda x: -x[0])
    return [f for _, f in scored[:MAX_FACTS]]


def export_markdown(conn, path) -> None:
    lines = ["# Faits déclarés", "", "Déclarés par l'utilisateur (`penny retenir`). Source de vérité : la base de Penny.",
             "", "## En vigueur", ""]
    lines += [f"- [{f.id}] {f.text} — le {f.date()}" for f in current(conn)] or ["- (aucun)"]
    old = history(conn)
    if old:
        lines += ["", "## Remplacés", ""] + [f"- [{f.id}] {f.text} — le {f.date()}, remplacé par [{f.replaced_by}]"
                                              for f in old]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

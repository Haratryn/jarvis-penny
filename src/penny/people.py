"""Personnes déclarées par l'utilisateur : qui est « moi », qui sont ses proches.

Couche « corrections et décisions de l'utilisateur » : ces faits sont DÉCLARÉS (confirmés par
l'utilisateur), jamais déduits en silence ; ils restent valables si le moteur change. Penny propose
des candidats d'après les fiches, l'utilisateur confirme.

Rattacher un document à une personne est une règle déterministe (le nom complet, prénom et nom,
apparaît dans la fiche ou le texte du document), pas un jugement du modèle."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,              -- tel que saisi ou confirmé par l'utilisateur
    relation    TEXT NOT NULL,              -- 'moi' ou un lien libre : conjoint, fils, mère…
    aliases     TEXT NOT NULL DEFAULT '[]', -- autres noms (nom de naissance, surnom complet)
    declared_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS people_one_me ON people(relation) WHERE relation = 'moi';
"""

# Organismes : écartés des candidats « personne » (heuristique, la confirmation fait foi).
ORG_WORDS = {
    "sa", "sas", "sarl", "eurl", "sci", "scp", "gie", "banque", "bank", "credit", "caisse", "mutuelle",
    "assurance", "assurances", "assureur", "impots", "finances", "publiques", "direction", "service",
    "services", "mairie", "prefecture", "ministere", "republique", "departement", "region", "conseil",
    "agence", "societe", "groupe", "centre", "hopital", "clinique", "cabinet", "ecole", "college", "lycee",
    "universite", "association", "club", "federation", "syndic", "notaire", "office", "edf", "engie",
    "orange", "sfr", "bouygues", "free", "caf", "cpam", "urssaf", "pole", "emploi", "france", "travail",
    "gouv", "national", "nationale", "public", "publique", "tresor", "poste", "la", "le", "les", "de", "du",
    "des", "et", "pour", "garage", "auto", "magasin", "boutique", "pharmacie", "laboratoire",
}
CIVILITY = {"m", "mr", "mme", "mlle", "monsieur", "madame", "mademoiselle", "dr", "docteur", "me", "maitre"}
POSSESSIVE = re.compile(r"\b(ma|mon|mes|moi|je|me)\b|\b[jm]['’]", re.IGNORECASE)


def normalize(text: str) -> str:
    """Minuscules, sans accents, mots séparés par une espace."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z]+", text.lower()))


def name_tokens(name: str) -> frozenset[str]:
    return frozenset(t for t in normalize(name).split() if t not in CIVILITY and len(t) > 1)


def is_possessive(question: str) -> bool:
    return bool(POSSESSIVE.search(question))


@dataclass
class Person:
    id: int
    name: str
    relation: str
    aliases: list[str] = field(default_factory=list)

    @property
    def is_me(self) -> bool:
        return self.relation == "moi"

    def label(self) -> str:
        return f"vous ({self.name})" if self.is_me else f"{self.name} ({self.relation})"

    def keys(self) -> list[frozenset[str]]:
        return [k for k in (name_tokens(n) for n in [self.name, *self.aliases]) if len(k) >= 2]

    def found_in(self, words: set[str]) -> bool:
        """Prénom ET nom présents : « Marie Dupont » ne se confond pas avec « Jean Dupont »."""
        return any(k <= words for k in self.keys())


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load(conn: sqlite3.Connection) -> list[Person]:
    try:
        rows = conn.execute("SELECT id, name, relation, aliases FROM people ORDER BY relation != 'moi', id")
        return [Person(r[0], r[1], r[2], json.loads(r[3] or "[]")) for r in rows]
    except sqlite3.OperationalError:  # base antérieure ouverte en lecture seule
        return []


def me(people: list[Person]) -> Person | None:
    return next((p for p in people if p.is_me), None)


def declare(conn: sqlite3.Connection, name: str, relation: str = "moi") -> Person:
    name = " ".join(name.split())
    if len(name_tokens(name)) < 2:
        raise ValueError("indiquez le prénom et le nom")
    relation = relation.strip() or "proche"
    if relation == "moi":
        conn.execute("DELETE FROM people WHERE relation = 'moi'")
    else:
        conn.execute("DELETE FROM people WHERE relation != 'moi' AND name = ?", (name,))
    cur = conn.execute("INSERT INTO people(name, relation, aliases, declared_at) VALUES (?,?,?,?)",
                       (name, relation, "[]", now()))
    conn.commit()
    return Person(cur.lastrowid, name, relation)


def add_alias(conn: sqlite3.Connection, person: Person, alias: str) -> None:
    if len(name_tokens(alias)) < 2:
        raise ValueError("indiquez le prénom et le nom")
    aliases = list(dict.fromkeys([*person.aliases, " ".join(alias.split())]))
    conn.execute("UPDATE people SET aliases = ? WHERE id = ?", (json.dumps(aliases, ensure_ascii=False), person.id))
    conn.commit()


def forget(conn: sqlite3.Connection, name: str) -> int:
    key = name_tokens(name)
    ids = [p.id for p in load(conn) if name_tokens(p.name) == key]
    conn.executemany("DELETE FROM people WHERE id = ?", [(i,) for i in ids])
    conn.commit()
    return len(ids)


def looks_like_person(name: str) -> bool:
    tokens = normalize(name).split()
    words = [t for t in tokens if t not in CIVILITY]
    return (2 <= len(words) <= 4 and not any(t in ORG_WORDS for t in tokens)
            and not re.search(r"\d", name) and all(len(t) > 1 for t in words))


def candidates(conn: sqlite3.Connection, limit: int = 8) -> list[tuple[str, int]]:
    """Personnes les plus souvent citées dans les fiches (« parties »), une fois par document.
    « DUPONT Jean » et « Jean Dupont » comptent ensemble ; le nom affiché est la forme la plus vue."""
    counts: Counter[frozenset[str]] = Counter()
    spellings: dict[frozenset[str], Counter[str]] = {}
    for (parties,) in conn.execute("SELECT parties FROM cards"):
        seen = set()
        for raw in json.loads(parties or "[]"):
            raw = str(raw).strip()
            if not looks_like_person(raw):
                continue
            key = name_tokens(raw)
            if key in seen:
                continue
            seen.add(key)
            counts[key] += 1
            spellings.setdefault(key, Counter())[" ".join(w.capitalize() if w.isupper() else w
                                                          for w in raw.split())] += 1
    known = {k for p in load(conn) for k in p.keys()}
    return [(spellings[k].most_common(1)[0][0], n) for k, n in counts.most_common()
            if k not in known][:limit]


def documents_citing(conn: sqlite3.Connection, name: str, limit: int = 5) -> list[tuple[str, str]]:
    """(chemin, titre) des documents dont la fiche cite cette personne : pour l'écran de l'utilisateur."""
    key = name_tokens(name)
    out = []
    for path, title, parties in conn.execute(
            "SELECT i.path, c.title, c.parties FROM cards c JOIN items i ON i.id = c.item_id "
            "WHERE i.gone = 0 ORDER BY c.doc_date DESC"):
        if any(name_tokens(str(p)) == key for p in json.loads(parties or "[]")):
            out.append((path, title or ""))
            if len(out) >= limit:
                break
    return out


def document_people(conn: sqlite3.Connection, item_id: str, people: list[Person]) -> list[Person]:
    """Personnes déclarées dont le nom complet figure dans la fiche ou le texte du document."""
    if not people:
        return []
    parts = [r[0] for r in conn.execute("SELECT text FROM chunks WHERE item_id = ?", (item_id,))]
    card = conn.execute("SELECT parties, title, subject FROM cards WHERE item_id = ?", (item_id,)).fetchone()
    if card:
        parts += [" ".join(json.loads(card[0] or "[]")), card[1] or "", card[2] or ""]
    words = set(normalize(" ".join(parts)).split())
    return [p for p in people if p.found_in(words)]


def export_markdown(conn: sqlite3.Connection, path) -> None:
    """Journal lisible (sous le compte penny) : ce que l'utilisateur a déclaré."""
    lines = ["# Personnes déclarées", "",
             "Déclarées ou confirmées par l'utilisateur (`penny moi`). Source de vérité : la base de Penny.", ""]
    for p in load(conn):
        alias = f" — aussi : {', '.join(p.aliases)}" if p.aliases else ""
        lines.append(f"- {p.label()}{alias}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

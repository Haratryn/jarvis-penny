"""Échéances (schéma validé le 10/12/2026) sur une famille inventée : toutes les dates retrouvées,
aucune inventée, chacune à la bonne personne ; corrections durables ; rythmes déclarés."""
import re
import shutil
from datetime import date

import pytest
from conftest import ROOT, FakeOneDrive

from penny import cli, db
from penny import deadlines as D
from penny import facts as F
from penny import people as P
from penny.decisions import ANALYSE, Decisions
from penny.extract import LocalExtractor
from penny.pipeline import Scanner
from test_people import FamilyLLM

TODAY = date(2026, 12, 10)

DOCS = {
    "cni-jean": (f"{ROOT}/Identite/cni-jean.md",
                 "# Carte nationale d'identité\n\nRépublique française.\nTitulaire : Jean Dupont\n"
                 "Né le 02/03/1984 à Tulle.\nDate d'expiration : 14/05/2031.\n"),
    "cni-leo": (f"{ROOT}/Identite/cni-leo.md",
                "# Carte nationale d'identité\n\nRépublique française.\nTitulaire : Léo Dupont\n"
                "Né le 09/01/2011.\nCarte valable jusqu'au 1er février 2027.\n"),
    "garantie": (f"{ROOT}/Maison/lave-linge.md",
                 "# Facture lave-linge\n\nFacture adressée à Jean Dupont, magasin Électro Tulle.\n"
                 "Facture du 03/03/2025, montant 549 euros.\nGarantie constructeur deux ans, jusqu'au 03/03/2027.\n"),
    "ct": (f"{ROOT}/Voiture/controle.md",
           "# Procès-verbal de contrôle technique\n\nVéhicule Clio, propriétaire : Marie Dupont.\n"
           "Contrôle effectué le 15/01/2025, favorable.\nProchain contrôle technique avant le 15/01/2027.\n"),
    "passee": (f"{ROOT}/Assurance/auto.md",
               "# Avis d'échéance assurance auto\n\nAssuré : Jean Dupont.\n"
               "Cotisation annuelle à régler avant le 01/10/2026.\n"),
    "sans": (f"{ROOT}/Divers/facture.md",
             "# Facture boulangerie\n\nFacture du 05/05/2026, montant 12 euros, merci de votre visite.\n"),
}

SENTENCE_KW = re.compile(r"expiration|valable|garantie|contrôle technique|avant le", re.I)


class DeadlineLLM(FamilyLLM):
    """Imite le modèle : une échéance par phrase « d'échéance » datée, plus deux erreurs typiques
    (date inventée, et citation réelle mais date qui n'y figure pas) que la règle doit écarter."""

    def __init__(self):
        super().__init__()
        self.deadline_calls = 0

    def chat_json(self, system, user, schema):
        if "echeances" not in schema.get("properties", {}):
            card = super().chat_json(system, user, schema)
            body = user.split("--- Début du document ---", 1)[-1]
            card["parties"] += re.findall(r"(?:propriétaire : |Assuré : )([^\n.,]+)", body)
            return card
        self.deadline_calls += 1
        items = []
        for sent in re.split(r"\n|(?<=\.) ", user):
            if SENTENCE_KW.search(sent) and D.find_dates(sent):
                d = D.find_dates(sent)[-1]
                kind = ("fin_garantie" if "arantie" in sent else "controle" if "ontrôle" in sent
                        else "paiement" if "régler" in sent else "expiration")
                items.append({"type": kind, "objet": kind.replace("_", " "), "date": d.isoformat(),
                              "citation": sent.strip()})
        items.append({"type": "expiration", "objet": "invention", "date": "2030-06-01",
                      "citation": "Ce document expire le 01/06/2030."})
        if items[:-1]:
            items.append({**items[0], "date": "2035-01-01"})  # citation réelle, date absente
        return {"echeances": items}


@pytest.fixture
def fam(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "today", lambda: TODAY)
    llm = DeadlineLLM()
    conn = db.connect(tmp_path / "data" / "penny.sqlite")
    scanner = Scanner(conn, FakeOneDrive(DOCS, tmp_path), LocalExtractor(), llm,
                      tmp_path / "data/sources", tmp_path / "data/markdown")
    Decisions(conn, ROOT).set("", ANALYSE)
    scanner.scan(ROOT)
    P.declare(conn, "Jean Dupont")
    P.declare(conn, "Léo Dupont", "fils")
    P.declare(conn, "Marie Dupont", "conjointe")
    yield type("Fam", (), dict(conn=conn, llm=llm, tmp=tmp_path, scanner=scanner))
    conn.close()
    shutil.rmtree(tmp_path, ignore_errors=True)


def by_what(conn):
    return {(r["kind"], r["due"]): r for r in conn.execute("SELECT * FROM deadlines")}


def test_toutes_les_dates_aucune_inventee(fam):
    examined, found = D.search(fam.conn, fam.llm)
    assert examined == len(DOCS)
    assert fam.llm.deadline_calls == len(DOCS) - 1, "document sans mot d'échéance : pas d'appel au modèle"
    got = set(by_what(fam.conn))
    assert got == {("expiration", "2031-05-14"), ("expiration", "2027-02-01"), ("fin_garantie", "2027-03-03"),
                   ("controle", "2027-01-15"), ("paiement", "2026-10-01")}
    dues = {k[1] for k in got}
    assert "2030-06-01" not in dues and "2035-01-01" not in dues, "dates inventées écartées par la règle"
    assert "2025-03-03" not in dues and "1984-03-02" not in dues, "dates d'émission ou de naissance non retenues"


def test_chaque_echeance_a_la_bonne_personne(fam):
    D.search(fam.conn, fam.llm)
    upcoming, past = D.listing(fam.conn)
    who = {r["due"].isoformat(): r["people"] for r in upcoming + past}
    assert who["2027-02-01"] == "Léo Dupont (fils)"
    assert who["2027-01-15"] == "Marie Dupont (conjointe)"
    assert who["2027-03-03"] == "vous (Jean Dupont)"


def test_horizon_et_passees(fam):
    D.search(fam.conn, fam.llm)
    upcoming, past = D.listing(fam.conn, horizon_days=183)
    assert [r["due"].isoformat() for r in upcoming] == ["2027-01-15", "2027-02-01", "2027-03-03"]
    assert [r["due"].isoformat() for r in past] == ["2026-10-01"]
    assert "2031-05-14" not in {r["due"].isoformat() for r in upcoming}


def test_rien_n_est_refait_et_document_modifie_reexamine(fam):
    D.search(fam.conn, fam.llm)
    calls = fam.llm.deadline_calls
    assert D.search(fam.conn, fam.llm) == (0, 0) and fam.llm.deadline_calls == calls
    fam.conn.execute("UPDATE items SET hash = 'sha256:nouveau' WHERE path LIKE '%controle.md'")
    fam.conn.execute("UPDATE processing SET hash = 'sha256:nouveau' WHERE item_id = "
                     "(SELECT id FROM items WHERE path LIKE '%controle.md')")
    fam.conn.commit()
    assert D.search(fam.conn, fam.llm)[0] == 1


def test_corrections_durables(fam):
    D.search(fam.conn, fam.llm)
    ct = next(r for r in D.listing(fam.conn)[0] if r["kind"] == "controle")
    assert D.mark(fam.conn, str(ct["id"]), "fausse")
    assert "controle" not in {r["kind"] for r in D.listing(fam.conn)[0]}
    # nouvelle extraction du même document : la correction tient toujours
    fam.conn.execute("DELETE FROM deadline_scans")
    fam.conn.commit()
    D.search(fam.conn, fam.llm)
    assert "controle" not in {r["kind"] for r in D.listing(fam.conn)[0]}
    paid = D.listing(fam.conn)[1][0]
    D.mark(fam.conn, str(paid["id"]), "reglee")
    assert D.listing(fam.conn)[1] == []
    assert D.mark(fam.conn, "999", "fausse") is None


def test_rythme_declare(fam, monkeypatch):
    F.declare(fam.conn, None, "Coiffeur toutes les 5 semaines, dernière fois le 2 décembre 2026")
    F.declare(fam.conn, None, "Mon club de basket est l'US Tulle")
    rec = D.recurring(fam.conn)
    assert len(rec) == 1 and rec[0]["what"] == "Coiffeur" and rec[0]["due"] == date(2027, 1, 6)
    assert rec[0]["due"] in {r["due"] for r in D.listing(fam.conn)[0]}
    monkeypatch.setattr(D, "today", lambda: date(2027, 1, 8))
    D.mark(fam.conn, rec[0]["source"], "reglee")
    assert D.recurring(fam.conn)[0]["due"] == date(2027, 2, 12), "réglée aujourd'hui : +5 semaines"


@pytest.mark.parametrize("text,expected", [
    ("valable jusqu'au 14/05/2031", date(2031, 5, 14)),
    ("expire le 14.05.31", date(2031, 5, 14)),
    ("échéance 2031-05-14", date(2031, 5, 14)),
    ("jusqu'au 1er février 2027", date(2027, 2, 1)),
    ("avant le 3 août 2027", date(2027, 8, 3)),
])
def test_formats_de_date(text, expected):
    assert expected in D.find_dates(text)


def test_date_impossible_ignoree():
    assert D.find_dates("le 31/02/2027") == []


@pytest.mark.parametrize("text,rule", [
    ("Coiffeur toutes les 5 semaines", (5, "w")),
    ("Vidange tous les 12 mois", (12, "m")),
    ("Dentiste tous les ans", None),
    ("Détartrage tous les 1 an", (1, "y")),
])
def test_rythmes(text, rule):
    assert D.recurrence(text) == rule


def _cli_env(fam, monkeypatch):
    for key, value in {"PENNY_ALLOW_ANY_USER": "1", "PENNY_DATA_DIR": str(fam.tmp / "data"),
                       "PENNY_CONFIG": str(fam.tmp / "absent.env"), "PENNY_SOURCE": "rclone",
                       "PENNY_OLLAMA_URL": "http://127.0.0.1:1"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("PENNY_LOCAL_ROOT", raising=False)


def test_cli_liste_et_corrige(fam, monkeypatch, capsys):
    _cli_env(fam, monkeypatch)
    D.search(fam.conn, fam.llm)
    cli.main(["echeances"])
    out = capsys.readouterr().out
    assert "15/01/2027" in out and "Léo Dupont (fils)" in out and "Déjà passées" in out
    assert "« " not in out, "citations seulement avec --citations"
    n = re.search(r"\[(\d+)\] 15/01/2027", out)[1]
    cli.main(["echeances", "--fausse", n])
    cli.main(["echeances", "--citations"])
    out = capsys.readouterr().out
    assert "15/01/2027" not in out and "« Carte valable jusqu'au 1er février 2027. »" in out


def test_diag_sans_contenu(fam, monkeypatch, capsys):
    _cli_env(fam, monkeypatch)
    D.search(fam.conn, fam.llm)
    cli.main(["diag"])
    out = capsys.readouterr().out
    assert f"Échéances : {len(DOCS)} document(s) examiné(s), 5 échéance(s)" in out
    assert "2027" not in out and "Dupont" not in out

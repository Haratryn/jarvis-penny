"""Faits déclarés : « Mon club de basket est … » l'emporte sur ce que Penny devine des documents.

Constaté le 07/12 : à « Quel est mon club de basket ? », Penny a cité une source et donné un club
faux ; aucun document ne dit clairement lequel est le sien (feuilles de match, convocations…)."""
import re

import pytest
from conftest import ROOT

from penny import cli, db
from penny import facts as F
from penny.search import NOT_FOUND, Searcher
from test_people import FamilyLLM, fam  # noqa: F401  (fixture : famille inventée)

CLUB = "Mon club de basket est l'Union Sportive de Tulle"


class FactLLM(FamilyLLM):
    """Cite le premier fait déclaré s'il y en a un ; sinon se trompe en citant la licence."""

    def chat(self, system, user):
        self.last_user = user
        if "[F1]" in user:
            return "Votre club est l'Union Sportive de Tulle [F1]."
        return "Votre club est Les Aiglons de Brive [1]." if "[1]" in user else NOT_FOUND


@pytest.fixture
def ff(fam):  # noqa: F811
    fam.llm.__class__ = FactLLM
    return fam


def ask(ff, q):
    return Searcher(ff.conn, ff.llm).ask(q, ROOT)


def test_fait_declare_prioritaire_et_cite(ff):
    assert "Aiglons" in ask(ff, "Quel est mon club de basket ?").text  # sans fait : la déduction fausse
    F.declare(ff.conn, ff.llm, CLUB)
    ans = ask(ff, "Quel est mon club de basket ?")
    assert "Union Sportive de Tulle [F1]" in ans.text
    assert [f.text for f in ans.facts] == [CLUB]
    assert ans.counts["faits_cites"] == 1
    context = ff.llm.last_user
    assert context.index("[F1]") < context.index("[1] Fichier"), "les faits passent avant les extraits"
    assert "déclaré par l'utilisateur le" in context


def test_fait_sans_rapport_non_fourni(ff):
    F.declare(ff.conn, ff.llm, CLUB)
    ask(ff, "Quelle est la date d'expiration de ma carte d'identité ?")
    assert "[F1]" not in ff.llm.last_user


def test_fait_trouve_meme_sans_document(tmp_path):
    conn = db.connect(tmp_path / "vide.sqlite")
    llm = FactLLM()
    F.declare(conn, llm, CLUB)
    ans = Searcher(conn, llm).ask("Quel est mon club de basket ?")
    assert "[F1]" in ans.text and ans.facts


def test_citation_de_fait_inventee_retiree(ff):
    F.declare(ff.conn, ff.llm, CLUB)
    ff.llm.chat = lambda s, u: "Votre club est l'Union Sportive de Tulle [F1][F7]."
    ans = ask(ff, "Quel est mon club de basket ?")
    assert "[F7]" not in ans.text and "[F1]" in ans.text


def test_remplacement_garde_l_historique_et_oubli_efface(ff):
    old = F.declare(ff.conn, ff.llm, "Mon club de basket est le CA Brive")
    new = F.declare(ff.conn, ff.llm, CLUB, replaces=[old.id])
    assert [f.text for f in F.current(ff.conn)] == [CLUB]
    assert [(f.text, f.replaced_by) for f in F.history(ff.conn)] == [("Mon club de basket est le CA Brive", new.id)]
    ask(ff, "Quel est mon club de basket ?")
    assert "CA Brive" not in ff.llm.last_user, "un fait remplacé n'est plus donné au modèle"
    assert F.forget(ff.conn, new.id)
    assert F.current(ff.conn) == [] and F.history(ff.conn) == [], "oubli : versions antérieures comprises"


def test_meme_sujet_detecte(ff):
    F.declare(ff.conn, ff.llm, "Mon club de basket est le CA Brive")
    F.declare(ff.conn, ff.llm, "Mon assureur auto est la MAIF")
    same = [f.text for f in F.same_subject(ff.conn, ff.llm, CLUB)]
    assert same == ["Mon club de basket est le CA Brive"]


def _cli_env(ff, monkeypatch):
    for key, value in {"PENNY_ALLOW_ANY_USER": "1", "PENNY_DATA_DIR": str(ff.tmp / "data"),
                       "PENNY_CONFIG": str(ff.tmp / "absent.env"), "PENNY_SOURCE": "rclone",
                       "PENNY_OLLAMA_URL": "http://127.0.0.1:1"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("PENNY_LOCAL_ROOT", raising=False)


def test_cli_retenir_remplacer_lister_oublier(ff, monkeypatch, capsys):
    """Modèles injoignables : le fait est retenu quand même (vecteur calculé plus tard)."""
    _cli_env(ff, monkeypatch)
    cli.main(["retenir", "Mon club de basket est le CA Brive"])
    monkeypatch.setattr("builtins.input", lambda prompt="": "o")
    cli.main(["retenir", CLUB])
    out = capsys.readouterr().out
    assert "Retenu [2]" in out and "historique" in out
    cli.main(["retenir", "--liste"])
    out = capsys.readouterr().out
    assert f"[2] {CLUB}" in out and "remplacé par [2]" in out
    journal = (ff.tmp / "data" / "decisions" / "faits.md").read_text()
    assert CLUB in journal
    cli.main(["retenir", "--oublier", "2"])
    cli.main(["retenir", "--liste"])
    assert "Aucun fait déclaré" in capsys.readouterr().out


def test_cli_refus_fait_trop_court(ff, monkeypatch):
    _cli_env(ff, monkeypatch)
    with pytest.raises(SystemExit):
        cli.main(["retenir", "abc"])


def test_diag_compte_sans_contenu(ff, monkeypatch, capsys):
    _cli_env(ff, monkeypatch)
    F.declare(ff.conn, ff.llm, CLUB)
    cli.main(["diag"])
    out = capsys.readouterr().out
    assert "1 fait(s) en vigueur" in out and "Tulle" not in out and not re.search(r"club", out, re.I)

"""« Ma carte d'identité » : Penny ne doit jamais attribuer à l'utilisateur le document d'un proche.

Famille inventée : Jean Dupont (l'utilisateur), Marie Dupont (conjointe), Léo Dupont (fils) ; trois
cartes d'identité, plus un document sans titulaire reconnaissable. Constaté le 07/12 sur le Mac :
plusieurs cartes trouvées, une date donnée sans dire à qui elle appartenait."""
import re
import shutil

import pytest
from conftest import ROOT, FakeLLM, FakeOneDrive

from penny import cli, db
from penny import people as P
from penny.decisions import ANALYSE, Decisions
from penny.extract import LocalExtractor
from penny.pipeline import Scanner
from penny.search import NO_IDENTITY, Searcher


def carte(nom: str, naissance: str, expiration: str) -> str:
    return (f"# Carte nationale d'identité\n\nRépublique française. Carte nationale d'identité.\n"
            f"Titulaire : {nom}\nNé(e) le {naissance}\nDate d'expiration de la carte : {expiration}\n")


FAMILY = {
    "c-jean": (f"{ROOT}/Identite/cni-1.md", carte("DUPONT Jean", "1984-03-02", "2031-05-14")),
    "c-marie": (f"{ROOT}/Identite/cni-2.md", carte("Marie DUPONT", "1986-07-21", "2029-11-30")),
    "c-leo": (f"{ROOT}/Identite/cni-3.md", carte("Léo Dupont", "2011-01-09", "2027-02-01")),
    "c-anon": (f"{ROOT}/Identite/scan-carte.md",
               "# Carte nationale d'identité\n\nCarte nationale d'identité. Date d'expiration de la carte : "
               "2030-01-01. Nom illisible.\n"),
    # Jean est cité dans beaucoup de documents… mais Marie dans plus encore : la proposition
    # d'identité ne peut pas être sûre, d'où la confirmation.
    **{f"f-m{i}": (f"{ROOT}/Factures/m{i}.md", f"# Facture {i}\n\nFacture d'électricité numéro {i}, adressée à Marie Dupont.\nMontant à régler sous trente jours.\n")
       for i in range(5)},
    **{f"f-j{i}": (f"{ROOT}/Factures/j{i}.md", f"# Facture J{i}\n\nFacture de téléphone numéro {i}, adressée à Jean Dupont.\nMontant à régler sous trente jours.\n")
       for i in range(3)},
    "c-club": (f"{ROOT}/Sport/licence.md",
               "# Licence basket\n\nFédération de basket-ball. Licence saison 2026-2027 du club Les Aiglons "
               "de Brive. Licencié : Léo Dupont, catégorie U16.\n"),
    "f-org": (f"{ROOT}/Factures/edf.md", "# Facture EDF\n\nEDF SA, Direction commerciale. Facture d'énergie du trimestre, montant à régler.\n"),
}


class FamilyLLM(FakeLLM):
    """Fiches : « parties » = noms trouvés dans le texte. Réponse : cite tous les extraits fournis."""

    def chat_json(self, system, user, schema):
        card = super().chat_json(system, user, schema)
        body = user.split("--- Début du document ---", 1)[-1]
        names = re.findall(r"(?:Titulaire : |adressée à )([^\n.,]+)", body)
        card["parties"] = names + (["EDF SA", "Direction commerciale"] if "EDF" in body else [])
        return card

    def chat(self, system, user):
        self.last_user = user
        n = len(re.findall(r"^\[\d+\] Fichier", user, re.M))
        return "Votre carte expire le 2029-11-30 " + "".join(f"[{i}]" for i in range(1, n + 1)) + "."


@pytest.fixture
def fam(tmp_path):
    llm = FamilyLLM()
    conn = db.connect(tmp_path / "data" / "penny.sqlite")
    scanner = Scanner(conn, FakeOneDrive(FAMILY, tmp_path), LocalExtractor(), llm,
                      tmp_path / "data/sources", tmp_path / "data/markdown")
    Decisions(conn, ROOT).set("", ANALYSE)
    scanner.scan(ROOT)
    yield type("Fam", (), dict(conn=conn, llm=llm, tmp=tmp_path))
    conn.close()
    shutil.rmtree(tmp_path, ignore_errors=True)


def ask(fam, question):
    return Searcher(fam.conn, fam.llm).ask(question, ROOT)


def source_names(ans):
    return {s.path.rsplit("/", 1)[-1] for s in ans.sources}


def test_sans_identite_rien_n_est_tranche_en_silence(fam):
    ans = ask(fam, "Quelle est la date d'expiration de ma carte d'identité ?")
    assert {"cni-1.md", "cni-2.md", "cni-3.md"} <= source_names(ans)
    assert NO_IDENTITY in ans.text


def test_ma_carte_ne_donne_que_la_mienne(fam):
    P.declare(fam.conn, "Jean Dupont")
    P.declare(fam.conn, "Marie Dupont", "conjointe")
    P.declare(fam.conn, "Léo Dupont", "fils")
    ans = ask(fam, "Quelle est la date d'expiration de ma carte d'identité ?")
    names = source_names(ans)
    assert "cni-1.md" in names and not names & {"cni-2.md", "cni-3.md"}
    assert "Marie Dupont (conjointe)" in ans.text and "écartés" in ans.text
    if "scan-carte.md" in names:
        assert "titulaire non identifié" in ans.text
    assert "Personnes concernées : vous (Jean Dupont)" in fam.llm.last_user  # le modèle le sait aussi


def test_proches_non_declares_signales(fam):
    """Seul « moi » est déclaré : les cartes des autres n'ont pas de personne reconnue → signalées."""
    P.declare(fam.conn, "Jean Dupont")
    ans = ask(fam, "Quelle est la date d'expiration de ma carte d'identité ?")
    assert "titulaire non identifié" in ans.text


def test_question_sur_un_proche_jamais_filtree(fam):
    P.declare(fam.conn, "Jean Dupont")
    P.declare(fam.conn, "Marie Dupont", "conjointe")
    ans = ask(fam, "Quelle est la date d'expiration de la carte d'identité de Marie ?")
    assert "cni-2.md" in source_names(ans)
    assert "écartés" not in ans.text
    assert "Personnes concernées par les sources" in ans.text  # plusieurs personnes : chacune nommée


def test_le_nom_de_famille_seul_ne_suffit_pas():
    jean = P.Person(1, "Jean Dupont", "moi")
    assert jean.found_in(set(P.normalize("DUPONT Jean, né le…").split()))
    assert not jean.found_in(set(P.normalize("Marie DUPONT").split()))
    assert not jean.found_in(set(P.normalize("Jeanne Dupont").split()))


@pytest.mark.parametrize("q,expected", [
    ("Quelle est la date d'expiration de ma carte ?", True),
    ("Où est mon contrat ?", True),
    ("J'ai un rendez-vous quand ?", True),
    ("Quand expire la carte de M. Dupont ?", False),
    ("Quelle est la date d'expiration de la carte de Marie ?", False),
])
def test_possessif(q, expected):
    assert P.is_possessive(q) is expected


def test_candidats_proposes_et_organismes_ecartes(fam):
    cands = P.candidates(fam.conn)
    names = [n for n, _ in cands]
    assert names[0] == "Marie Dupont", "un proche peut être le plus cité : d'où la confirmation"
    assert "Jean Dupont" in names and "Dupont Jean" not in names, "« DUPONT Jean » compte avec « Jean Dupont »"
    assert not any("EDF" in n or "Direction" in n for n in names)
    P.declare(fam.conn, "Jean Dupont")
    assert "Jean Dupont" not in [n for n, _ in P.candidates(fam.conn)], "déjà déclaré : plus proposé"


def test_declaration_refusee_sans_prenom_et_nom(fam):
    with pytest.raises(ValueError):
        P.declare(fam.conn, "Dupont")


def _cli_env(fam, monkeypatch):
    for key, value in {"PENNY_ALLOW_ANY_USER": "1", "PENNY_DATA_DIR": str(fam.tmp / "data"),
                       "PENNY_CONFIG": str(fam.tmp / "absent.env"), "PENNY_SOURCE": "rclone"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("PENNY_LOCAL_ROOT", raising=False)


def test_cli_moi_propose_confirme_et_proches(fam, monkeypatch, capsys):
    _cli_env(fam, monkeypatch)
    # Penny propose Marie en premier ; l'utilisateur choisit 2 (Jean), puis Marie = conjointe, Léo = fils
    answers = iter(["2", "v", "conjointe", "fils"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers, ""))
    cli.main(["moi"])
    out = capsys.readouterr().out
    assert "1) Marie Dupont" in out and "Enregistré : vous (Jean Dupont)" in out
    assert "Factures/m0.md" in out, "« v » montre les documents qui citent la personne"
    people = {p.name: p.relation for p in P.load(db.connect(fam.tmp / "data" / "penny.sqlite"))}
    assert people == {"Jean Dupont": "moi", "Marie Dupont": "conjointe", "Léo Dupont": "fils"}
    journal = (fam.tmp / "data" / "decisions" / "personnes.md").read_text()
    assert "vous (Jean Dupont)" in journal
    cli.main(["moi", "--liste"])
    assert "Léo Dupont (fils)" in capsys.readouterr().out
    cli.main(["moi", "--oublier", "Léo Dupont"])
    assert "Léo" not in "".join(p.name for p in P.load(db.connect(fam.tmp / "data" / "penny.sqlite")))


def test_diag_ne_contient_aucun_nom(fam, monkeypatch, capsys):
    _cli_env(fam, monkeypatch)
    P.declare(fam.conn, "Jean Dupont")
    cli.main(["diag"])
    assert "Dupont" not in capsys.readouterr().out


def test_club_de_mon_fils_ecarte_et_explique(fam, monkeypatch, capsys):
    """« Quel est mon club de basket ? » : la seule licence est celle du fils. Penny ne la donne pas
    comme la mienne, mais dit qu'elle l'a écartée et montre où chercher ; --expliquer le détaille."""
    P.declare(fam.conn, "Jean Dupont")
    P.declare(fam.conn, "Léo Dupont", "fils")
    fam.llm.chat = lambda system, user: "Je n'ai pas trouvé la réponse dans les documents analysés."
    ans = ask(fam, "Quel est mon club de basket ?")
    assert "Léo Dupont (fils)" in ans.text and "écartés" in ans.text
    assert ans.counts["ecartes_autre_personne"] >= 1 and ans.counts["reponse"] == "non_trouvee"
    assert any("ÉCARTÉ" in line and "licence.md" in line for line in ans.trace)
    assert not any("Dupont" in str(v) for v in ans.counts.values()), "résumé : nombres seuls"


def test_pas_trouve_mais_documents_lies_montres(fam):
    fam.llm.chat = lambda system, user: "Je n'ai pas trouvé la réponse dans les documents analysés."
    ans = ask(fam, "Quel est le club de basket de Léo ?")
    assert "licence.md" in {p.path.rsplit("/", 1)[-1] for p in ans.related}

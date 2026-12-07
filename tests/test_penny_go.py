"""penny-go : l'assistant enchaîne les étapes et ne fait que ce qui manque (simulé hors Mac).

Les commandes du Mac (uname, id, git, curl, osascript, sudo, launchctl) et les commandes de Penny
(penny-lancer, penny-acces) sont remplacées par des scripts qui notent leurs appels. Les réponses
de l'utilisateur sont données sur l'entrée standard."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mac" / "penny-go"
COMMIT = "0123456789ab"

STUBS = {
    "uname": "echo Darwin",
    "id": 'case "$1" in -un) echo "${FAKE_USER:-dev}" ;; -u) echo "${FAKE_UID:-501}" ;; esac',
    "git": r'''echo "git $*" >> "$LOG"
case "$*" in
  *rev-list*) echo "${BEHIND:-0}" ;;
  *rev-parse*) echo "${HEAD_COMMIT}" ;;
esac''',
    # curl -s -m N <url> : répond si le port est dans $UP
    "curl": r'''url="${@: -1}"; port="${url#http://127.0.0.1:}"; port="${port%%/*}"
[[ -f "$UP_FILE" ]] && UP="$(cat "$UP_FILE")"
[[ " $UP " == *" $port "* ]] && { echo '{"version":"0.40.5"}'; exit 0; } || exit 7''',
    # l'appli quitte si STUBBORN n'est pas défini ; sinon seul pkill l'arrête
    "osascript": 'echo "osascript $*" >> "$LOG"; [[ -n "${STUBBORN:-}" ]] || echo "${UP/11434/}" > "$UP_FILE"',
    "pkill": 'echo "pkill $*" >> "$LOG"; echo "${UP/11434/}" > "$UP_FILE"',
    "sleep": 'exit 0',
    # le déploiement remplace l'assistant installé par une « nouvelle version » si NEW_GO est fourni
    "sudo": r'''echo "sudo $*" >> "$LOG"; [[ "$1" == "-v" ]] && exit 0
[[ "$1" == ./scripts/mac/deploy-penny.sh && -n "${NEW_GO:-}" ]] && cp "$NEW_GO" "$PENNY_GO_BIN"
exit 0''',
    "penny-acces": r'''echo "acces $*" >> "$LOG"
if [[ "$1" == voir ]]; then cat "$VOIR" 2>/dev/null; fi''',
    # penny-lancer etat : réponses successives etat.1, etat.2…
    "penny-lancer": r'''echo "lancer $*" >> "$LOG"
if [[ "$1" == etat ]]; then
  n=$(( $(cat "$ETAT_N" 2>/dev/null || echo 0) + 1 )); echo $n > "$ETAT_N"
  f="$ETAT_DIR/etat.$n"; [[ -f "$f" ]] || f="$ETAT_DIR/etat.last"
  cat "$f"; grep -q "acces=ok" "$f" || exit 3
fi''',
}


def etat(**kw):
    base = dict(acces="ok", fichiers=10, nouveaux=0, a_decider=0, analyser=10, inventaire=0, ignorer=0,
                a_traiter=0, a_traiter_ocr=0, a_traiter_images=0, illisibles=0, identite=1)
    base.update(kw)
    return "Réveil de OneDrive…\n" + "\n".join(f"{k}={v}" for k, v in base.items()) + "\n"


@pytest.fixture
def mac(tmp_path):
    home = tmp_path / "home"
    od = home / "Library/CloudStorage/OneDrive-Personnel"
    (od / "Administratif" / "Impots").mkdir(parents=True)
    (od / "A TRIER").mkdir()
    opt = tmp_path / "opt"
    (opt / "releases" / COMMIT).mkdir(parents=True)
    (opt / "current").symlink_to(opt / "releases" / COMMIT)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        f = bin_dir / name
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    for name in ("launchctl", "seq"):
        if name == "launchctl":
            f = bin_dir / name
            f.write_text('#!/usr/bin/env bash\necho "launchctl $*" >> "$LOG"\n')
            f.chmod(0o755)
    etats = tmp_path / "etats"
    etats.mkdir()
    log = tmp_path / "log"
    log.write_text("")
    env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}", LOG=str(log),
               PENNY_REPO=str(repo), PENNY_OPT=str(opt), PENNY_LANCER=str(bin_dir / "penny-lancer"),
               PENNY_ACCES=str(bin_dir / "penny-acces"), HEAD_COMMIT=COMMIT, UP="11435",
               UP_FILE=str(tmp_path / "up"), ETAT_DIR=str(etats), ETAT_N=str(tmp_path / "etat_n"),
               VOIR=str(tmp_path / "voir"))
    return type("Mac", (), dict(env=env, od=od, etats=etats, log=log, tmp=tmp_path))


def run(mac, *args, answers="", **env):
    e = dict(mac.env, **{k: str(v) for k, v in env.items()})
    r = subprocess.run(["bash", str(SCRIPT), *args], env=e, input=answers, capture_output=True,
                       text=True, timeout=60)
    return r, mac.log.read_text().splitlines()


def test_parcours_complet_ne_fait_que_ce_qui_manque(mac):
    target = str(mac.od / "Administratif")
    (mac.etats / "etat.1").write_text(etat(a_decider=5, analyser=5))
    (mac.etats / "etat.last").write_text(etat(a_traiter=3, a_traiter_ocr=2))
    # revue : r ; analyse : Entrée (oui) ; noms : Entrée (non) ; une question ; fin
    r, log = run(mac, "Administratif", answers="r\n\n\nOù est mon avis d'impôt ?\n\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Penny à jour" in r.stdout
    assert not any(l.startswith("sudo ./scripts") for l in log), "déjà à jour : pas de déploiement"
    assert not any("osascript" in l for l in log)
    assert f"acces ajouter {target} --discret" in log
    assert f"lancer dossiers {target}" in log, "r : revue sous-dossier par sous-dossier"
    assert f"lancer scan {target} --ocr" in log, "OCR toujours, sans les noms par défaut"
    assert f"lancer status {target}" in log
    assert f"lancer ask Où est mon avis d'impôt ? --root {target}" in log
    assert "3 document(s), 2 scan(s) PDF" in r.stdout


def test_rien_a_faire(mac):
    (mac.etats / "etat.last").write_text(etat())
    (mac.etats / "etat.last").write_text(etat(deja_analyses=6, deja_sans_texte=3, deja_non_pris_en_charge=1))
    r, log = run(mac, "A TRIER", answers="\n")
    assert r.returncode == 0, r.stderr
    assert "rien à analyser" in r.stdout
    assert "6 analysés" in r.stdout and "3 sans texte" in r.stdout and "1 de format non pris" in r.stdout
    assert not any(l.startswith("lancer dossiers") or l.startswith("lancer scan") for l in log)


def test_refus_de_l_analyse_respecte(mac):
    (mac.etats / "etat.last").write_text(etat(a_traiter=4))
    r, log = run(mac, "A TRIER", answers="n\n\n")
    assert r.returncode == 0
    assert not any(l.startswith("lancer scan") for l in log)


def test_gros_lot_premier_essai_de_50_avec_noms(mac):
    (mac.etats / "etat.last").write_text(etat(a_traiter=900))
    r, log = run(mac, "A TRIER", answers="l\n\no\n\n")
    assert f"lancer scan {mac.od / 'A TRIER'} --ocr --limit 50 --details" in log
    assert "h " in r.stdout, "durée en heures"


def test_ollama_du_developpeur_quitte(mac):
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "A TRIER", answers="\n\n", UP="11434 11435")
    assert any(l.startswith("osascript") for l in log)


def test_ollama_tenace_arret_force_de_vos_seuls_processus(mac):
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "A TRIER", answers="\n\n\n", UP="11434 11435", STUBBORN=1)
    assert r.returncode == 0, r.stderr
    kills = [l for l in log if l.startswith("pkill")]
    assert kills and all("-u 501" in l for l in kills), "jamais les processus de penny"
    assert "Ollama de votre compte arrêté" in r.stdout


def test_nouvelle_version_deployee(mac):
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "A TRIER", answers="\n\n\n", BEHIND=2, HEAD_COMMIT="fedcba987654")
    assert "git -C " + mac.env["PENNY_REPO"] + " pull -q --ff-only" in log
    assert "sudo ./scripts/mac/deploy-penny.sh" in log


def test_apres_deploiement_la_nouvelle_version_prend_la_main(mac):
    """Régression du 02/12 : l'assistant installé était comparé à lui-même après le déploiement ;
    l'ancienne version continuait (et lançait l'OCR des images)."""
    installed = mac.tmp / "bin-go" / "penny-go"
    installed.parent.mkdir()
    installed.write_bytes(SCRIPT.read_bytes())
    installed.chmod(0o755)
    new = mac.tmp / "nouveau-penny-go"
    new.write_text('#!/usr/bin/env bash\necho "NOUVELLE VERSION $*"\n')
    new.chmod(0o755)
    e = dict(mac.env, HEAD_COMMIT="fedcba987654", NEW_GO=str(new), PENNY_GO_BIN=str(installed))
    r = subprocess.run(["bash", str(installed), "A TRIER"], env=e, input="\n", capture_output=True,
                       text=True, timeout=60)
    assert "NOUVELLE VERSION A TRIER" in r.stdout, r.stdout + r.stderr


def test_deploiement_refuse_on_continue(mac):
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "A TRIER", answers="n\n\n", HEAD_COMMIT="fedcba987654")
    assert r.returncode == 0
    assert "sudo ./scripts/mac/deploy-penny.sh" not in log


def test_ollama_de_penny_arrete_et_non_relancable(mac):
    r, log = run(mac, "A TRIER", answers="\n", UP="")
    assert r.returncode != 0 and "ne répond toujours pas" in r.stderr
    assert any("kickstart -k system/local.penny.ollama" in l for l in log)
    assert not any(l.startswith("acces") for l in log), "on s'arrête avant de toucher aux droits"


def test_acces_refuse_diagnostic(mac):
    (mac.etats / "etat.last").write_text("acces=refuse\n")
    r, log = run(mac, "A TRIER")
    assert r.returncode == 1
    assert f"lancer onedrive check {mac.od / 'A TRIER'}" in log
    assert "Fichiers et dossiers" in r.stdout


def test_menu_dossiers_deja_ouverts(mac):
    (mac.tmp / "voir").write_text("Dossiers lisibles par Penny :\n"
                                  "  ~/Library/CloudStorage/OneDrive-Personnel/A TRIER\n")
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, answers="1\n\n")
    assert "1) A TRIER" in r.stdout
    assert f"lancer etat {mac.od / 'A TRIER'}" in log


def test_menu_navigation_dans_le_onedrive(mac):
    (mac.etats / "etat.last").write_text(etat())
    # aucun dossier ouvert : 1 = autre dossier ; le OneDrive liste « A TRIER » (1) et « Administratif » (2) ;
    # entrer dans Administratif, puis Entrée = le choisir
    r, log = run(mac, answers="1\n2\n\n\n")
    assert r.returncode == 0, r.stderr
    assert f"lancer etat {mac.od / 'Administratif'}" in log


@pytest.mark.parametrize("user,uid", [("penny", 502), ("root", 0)])
def test_refus_sous_penny_ou_root(mac, user, uid):
    r, log = run(mac, "A TRIER", FAKE_USER=user, FAKE_UID=uid)
    assert r.returncode != 0 and log == []


def test_dossier_introuvable(mac):
    r, log = run(mac, "Inexistant")
    assert r.returncode != 0 and "introuvable" in r.stderr


LANCER = SCRIPT.parent / "penny-lancer"


def test_lancer_rend_la_main_quand_sa_sortie_est_lue(tmp_path):
    """Régression du 01/12 : $(penny-lancer etat …) restait bloqué jusqu'à 10 min, la boucle de
    réveil en arrière-plan gardant la sortie ouverte."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {"uname": "echo Darwin", "id": STUBS["id"], "caffeinate": 'shift; exec "$@"',
             "sudo": '[[ "$1" == -v ]] && exit 0; echo acces=ok'}
    for name, body in stubs.items():
        f = bin_dir / name
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(0o755)
    folder = tmp_path / "OneDrive" / "Dossier"
    folder.mkdir(parents=True)
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", D=str(folder), L=str(LANCER))
    r = subprocess.run(["bash", "-c", 'out="$(bash "$L" etat "$D")"; echo "$out"'], env=env,
                       capture_output=True, text=True, timeout=20)
    assert "acces=ok" in r.stdout
    leftover = subprocess.run(["pgrep", "-f", "sleep 600"], capture_output=True, text=True).stdout
    assert leftover.strip() == "", "aucune boucle de réveil ne doit survivre"


def test_images_laissees_de_cote_par_defaut(mac):
    (mac.etats / "etat.last").write_text(etat(a_traiter=5, a_traiter_images=300))
    # images : Entrée (non) ; analyse : Entrée (oui) ; noms : Entrée (non) ; fin
    r, log = run(mac, "A TRIER", answers="\n\n\n\n")
    assert f"lancer scan {mac.od / 'A TRIER'} --ocr --sans-images" in log
    assert "--limit" not in " ".join(log), "5 documents : pas de lot"


def test_images_lues_si_demande(mac):
    (mac.etats / "etat.last").write_text(etat(a_traiter=5, a_traiter_images=300))
    r, log = run(mac, "A TRIER", answers="o\nt\n\n\n\n")
    assert f"lancer scan {mac.od / 'A TRIER'} --ocr" in log
    assert "--sans-images" not in " ".join(log)


def test_tous_les_dossiers_ouverts_enchaines(mac):
    (mac.tmp / "voir").write_text("Dossiers lisibles par Penny :\n"
                                  "  ~/Library/CloudStorage/OneDrive-Personnel/A TRIER\n"
                                  "  ~/Library/CloudStorage/OneDrive-Personnel/Administratif\n")
    (mac.etats / "etat.1").write_text(etat(a_traiter=4))                  # A TRIER
    (mac.etats / "etat.2").write_text(etat(a_traiter=0, a_decider=0))    # Administratif : à jour
    (mac.etats / "etat.last").write_text(etat())
    # choix : Entrée = t (tous) ; analyse : Entrée ; noms : Entrée (non) ; questions : fin
    r, log = run(mac, answers="\n\n\n\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "t) tous les dossiers ouverts" in r.stdout
    scans = [l for l in log if l.startswith("lancer scan")]
    assert scans == [f"lancer scan {mac.od / 'A TRIER'} --ocr"], "seul le dossier qui a du travail"
    assert "lancer status" in log, "état global"


def test_option_tous_et_dossier_illisible_saute(mac):
    (mac.tmp / "voir").write_text("  ~/Library/CloudStorage/OneDrive-Personnel/A TRIER\n"
                                  "  ~/Library/CloudStorage/OneDrive-Personnel/Administratif\n")
    (mac.etats / "etat.1").write_text("acces=refuse\n")
    (mac.etats / "etat.2").write_text(etat(a_traiter=2))
    r, log = run(mac, "--tous", answers="\n\n\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "dossier sauté" in r.stdout
    assert [l for l in log if l.startswith("lancer scan")] == [f"lancer scan {mac.od / 'Administratif'} --ocr"]


def test_ask_sur_tous_les_dossiers(mac):
    (mac.tmp / "voir").write_text("  ~/Library/CloudStorage/OneDrive-Personnel/A TRIER\n"
                                  "  ~/Library/CloudStorage/OneDrive-Personnel/Administratif\n")
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "--tous", answers="Où est le contrat ?\n\n")
    assert "lancer ask Où est le contrat ?" in log


def test_toute_la_sous_arborescence_par_defaut(mac):
    (mac.etats / "etat.1").write_text(etat(a_decider=40, analyser=0))
    (mac.etats / "etat.last").write_text(etat(a_traiter=40))
    r, log = run(mac, "A TRIER", answers="\n\n\n\n")
    assert f"lancer dossiers {mac.od / 'A TRIER'} --decider  analyser" in log
    assert "toute la sous-arborescence sera analysée" in r.stdout
    assert f"lancer scan {mac.od / 'A TRIER'} --ocr" in log


def test_plus_tard_ne_decide_rien(mac):
    (mac.etats / "etat.last").write_text(etat(a_decider=40, analyser=0))
    r, log = run(mac, "A TRIER", answers="p\n\n")
    assert not any(l.startswith("lancer dossiers") for l in log)


def test_identite_proposee_avant_les_questions(mac):
    (mac.etats / "etat.last").write_text(etat(identite=0))
    r, log = run(mac, "A TRIER", answers="\n\n")
    assert "lancer moi" in log
    r, log = run(mac, "A TRIER", answers="n\n\n")
    assert log.count("lancer moi") == 1, "refusé : rien de plus"


def test_tous_les_dossiers_d_un_niveau_avec_exclusion_et_decision_unique(mac):
    """Racine du OneDrive : [*] ouvre tous les dossiers du niveau (sauf ceux exclus) ; [A] décide
    « tout analyser » une fois pour tous ; puis tout est analysé à la suite."""
    (mac.od / "Papiers").mkdir()
    (mac.etats / "etat.1").write_text(etat(a_decider=10, analyser=0))   # A TRIER
    (mac.etats / "etat.2").write_text(etat(a_traiter=5))                # A TRIER, après décision
    (mac.etats / "etat.3").write_text(etat(a_decider=7, analyser=0))    # Administratif
    (mac.etats / "etat.last").write_text(etat(a_traiter=5))
    # menu : 1 = autre dossier (aucun ouvert) ; * ; exclure 3 (Papiers) ; A ; analyse ; noms non ; fin
    r, log = run(mac, answers="1\n*\n3\nA\n\n\n\n")
    assert r.returncode == 0, r.stdout + r.stderr
    opened = [l for l in log if l.startswith("acces ajouter")]
    assert len(opened) == 2 and not any("Papiers" in l for l in opened)
    decided = [l for l in log if "--decider" in l]
    assert len(decided) == 2, "[A] : appliqué au second dossier sans redemander"
    assert len([l for l in log if l.startswith("lancer scan")]) == 2


def test_point_d_exclamation_retient_un_fait(mac):
    (mac.etats / "etat.last").write_text(etat())
    r, log = run(mac, "A TRIER", answers="! Mon club de basket est l'US Tulle\nQuel est mon club ?\n\n")
    assert "lancer retenir Mon club de basket est l'US Tulle" in log
    assert any(l.startswith("lancer ask Quel est mon club ?") for l in log)

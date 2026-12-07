"""penny-auto : mise à jour de nuit, simulée hors Mac (commandes du Mac remplacées par des scripts)."""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mac" / "penny-auto"

SCAN_OUT = {
    "A TRIER": "Inventaire : 100 fichiers (3 nouveaux, 2 modifiés, 0 déplacés ou renommés, 0 disparus)\n"
               "Ce passage : 4 analysés, 1 sans texte, 0 ignorés, 1 en erreur\nReste à traiter : 0\n",
    "Basket": "Inventaire : 50 fichiers (1 nouveaux, 0 modifiés, 0 déplacés ou renommés, 0 disparus)\n"
              "7 fichiers dans des dossiers à décider, non analysés : penny dossiers \"x\"\n"
              "Ce passage : 1 analysés, 0 sans texte, 0 ignorés, 0 en erreur\nReste à traiter : 0\n",
}

STUBS = {
    "uname": "echo Darwin",
    "id": 'case "$1" in -un) echo "${FAKE_USER:-dev}" ;; -u) echo "${FAKE_UID:-501}" ;; esac',
    "sudo": r'''echo "sudo $*" >> "$STUB_LOG"
if [[ "$1" == -n ]]; then [[ -f "$SUDOERS_DIR/penny-auto" ]] && exit 0 || exit 1; fi
case "$1" in
  visudo) grep -q "NOPASSWD" "$3" ;;
  install) cp "${@: -2:1}" "${@: -1}" ;;
  rm) shift; rm "$@" ;;
esac''',
    "launchctl": r'''echo "launchctl $*" >> "$STUB_LOG"
case "$1" in
  print) [[ -f "$AGENT_STATE" ]] ;;
  bootstrap) touch "$AGENT_STATE" ;;
  bootout) rm -f "$AGENT_STATE" ;;
esac''',
    "plutil": r'''case "$1" in
  -lint) grep -q "<plist" "$2" ;;
  -extract) key="${2##*.}"; grep -A0 "<key>$key</key>" "${@: -1}" | sed -n "s/.*<key>$key<\/key><integer>\([0-9]*\)<.*/\1/p" ;;
esac''',
    "osascript": 'echo "notif $*" >> "$STUB_LOG"',
    "curl": '[[ -n "${OLLAMA_UP:-1}" && "${OLLAMA_UP:-1}" != 0 ]]',
    "pgrep": '[[ -n "${SCAN_RUNNING:-}" ]]',
    "penny-acces": r'''[[ "$1" == voir ]] && printf '%s\n' "Dossiers lisibles par Penny :" \
  "  ~/Library/CloudStorage/OneDrive-Personnel/A TRIER" "  ~/Library/CloudStorage/OneDrive-Personnel/Basket"''',
    "penny-lancer": r'''echo "lancer $*" >> "$STUB_LOG"
d="$(basename "$2")"; [[ "$d" == "${FAIL_DIR:-}" ]] && { echo "Erreur : illisible"; exit 1; }
cat "$SCAN_DIR/$d"''',
}


@pytest.fixture
def mac(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        f = bin_dir / name
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(0o755)
    scans = tmp_path / "scans"
    scans.mkdir()
    for name, out in SCAN_OUT.items():
        (scans / name).write_text(out)
    sudoers = tmp_path / "sudoers.d"
    sudoers.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "log"
    log.write_text("")
    env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}", STUB_LOG=str(log),
               PENNY_SUDOERS_DIR=str(sudoers), SUDOERS_DIR=str(sudoers), AGENT_STATE=str(tmp_path / "agent"),
               PENNY_LANCER=str(bin_dir / "penny-lancer"), PENNY_ACCES=str(bin_dir / "penny-acces"),
               SCAN_DIR=str(scans))
    return type("Mac", (), dict(env=env, home=home, log=log, sudoers=sudoers, tmp=tmp_path))


def run(mac, *args, **env):
    e = dict(mac.env, **{k: str(v) for k, v in env.items()})
    r = subprocess.run(["bash", str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=60)
    return r, mac.log.read_text().splitlines()


def last(mac):
    return (mac.home / "Library/Logs/penny/derniere-actualisation.txt").read_text()


def test_activer_regle_limitee_et_tache(mac):
    r, log = run(mac, "activer", "--heure", "2")
    assert r.returncode == 0, r.stdout + r.stderr
    rule = (mac.sudoers / "penny-auto").read_text()
    assert "dev ALL=(penny) NOPASSWD:" in rule
    allowed = rule.split("NOPASSWD:")[1]
    assert "penny scan *" in allowed and "penny etat *" in allowed and "penny --version" in allowed
    assert "ask" not in allowed and "docs" not in allowed and "moi" not in allowed and "ALL" not in allowed
    plist = (mac.home / "Library/LaunchAgents/local.penny.actualisation.plist").read_text()
    assert "<integer>2</integer>" in plist and "<string>lancer</string>" in plist
    assert any(l.startswith("launchctl bootstrap gui/501") for l in log)
    r, _ = run(mac, "statut")
    assert "activée : chaque nuit à 2 h 17" in r.stdout and "règle sudo active" in r.stdout


def test_activer_deux_fois_sans_doublon(mac):
    run(mac, "activer")
    r, log = run(mac, "activer")
    assert r.returncode == 0 and "règle sudo déjà en place" in r.stdout
    assert sum(1 for l in log if l.startswith("sudo install")) == 1


def test_heure_invalide(mac):
    r, _ = run(mac, "activer", "--heure", "25")
    assert r.returncode != 0 and not (mac.sudoers / "penny-auto").exists()


def test_passage_resume_en_nombres_et_notification(mac):
    run(mac, "activer")
    r, log = run(mac, "lancer")
    assert r.returncode == 0, r.stdout + r.stderr
    scans = [l for l in log if l.startswith("lancer scan")]
    assert len(scans) == 2 and all(l.endswith("--ocr --sans-images") for l in scans)
    summary = last(mac)
    assert "2 dossier(s) : 4 nouveau(x), 2 modifié(s), 5 analysé(s), 1 en erreur ; 7 à décider" in summary
    assert any(l.startswith("notif") and "5 analysé(s)" in l for l in log)
    assert not any("--decider" in l or "dossiers" in l.split()[1:2] for l in log if l.startswith("lancer")), \
        "ne décide jamais à la place de l'utilisateur"


def test_dossier_en_echec_n_arrete_pas_les_autres(mac):
    run(mac, "activer")
    r, _ = run(mac, "lancer", FAIL_DIR="A TRIER")
    assert "1 dossier(s) en échec" in last(mac) and "1 analysé(s)" in last(mac)


def test_sans_regle_sudo_rien_n_est_lance(mac):
    r, log = run(mac, "lancer")
    assert r.returncode != 0 and "règle sudo absente" in last(mac)
    assert not any(l.startswith("lancer scan") for l in log)


def test_modeles_arretes(mac):
    run(mac, "activer")
    r, log = run(mac, "lancer", OLLAMA_UP=0)
    assert "modèles de Penny ne répondent pas" in last(mac)
    assert not any(l.startswith("lancer scan") for l in log)


def test_analyse_manuelle_en_cours_passage_reporte(mac):
    run(mac, "activer")
    r, log = run(mac, "lancer", SCAN_RUNNING=1)
    assert r.returncode == 0 and "reporté" in r.stdout
    assert not any(l.startswith("lancer scan") for l in log)


def test_verrou_d_un_passage_interrompu_repris(mac):
    run(mac, "activer")
    lock = mac.home / "Library/Logs/penny/actualisation.lock"
    lock.mkdir(parents=True)
    (lock / "pid").write_text("999999")  # processus mort
    r, log = run(mac, "lancer")
    assert any(l.startswith("lancer scan") for l in log) and not lock.exists()


def test_desactiver(mac):
    run(mac, "activer")
    r, log = run(mac, "desactiver")
    assert r.returncode == 0
    assert not (mac.sudoers / "penny-auto").exists()
    assert not (mac.home / "Library/LaunchAgents/local.penny.actualisation.plist").exists()
    assert any(l.startswith("launchctl bootout") for l in log)


@pytest.mark.parametrize("user,uid", [("penny", 502), ("root", 0)])
def test_refus_sous_penny_ou_root(mac, user, uid):
    r, log = run(mac, "activer", FAKE_USER=user, FAKE_UID=uid)
    assert r.returncode != 0 and log == []

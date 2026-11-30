"""penny-acces : droits d'accès (ACL) donnés à Penny, simulés hors Mac.

uname, id, chmod et ls sont remplacés par des scripts qui tiennent les ACL dans un fichier :
on vérifie quels droits le script pose, où, et ce qu'il refuse. Le format de « ls -led » imite
celui de macOS (supposé d'après la documentation ; à confirmer sur le Mac)."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mac" / "penny-acces"

STUBS = {
    "uname": 'echo Darwin',
    "id": 'case "$1" in -un) echo dev ;; -u) echo 501 ;; esac',
    # chmod [-R] (+a|-a) "<ace>" <chemin> : état dans $ACL_DB (chemin<TAB>ace)
    "chmod": r'''
rec=0; [[ "$1" == "-R" ]] && { rec=1; shift; }
op="$1"; ace="$2"; path="$3"
echo "$op|$rec|$ace|$path" >> "$ACL_LOG"
targets=("$path"); [[ $rec == 1 ]] && mapfile -t targets < <(find "$path")
for t in "${targets[@]}"; do
  if [[ "$(basename "$t")" == refuse* ]]; then echo "chmod: $t: Operation not permitted" >&2; continue; fi
  if [[ "$op" == "+a" ]]; then printf '%s\t%s\n' "$t" "$ace" >> "$ACL_DB"
  else grep -vxF "$(printf '%s\t%s' "$t" "$ace")" "$ACL_DB" > "$ACL_DB.tmp" || true; mv "$ACL_DB.tmp" "$ACL_DB"; fi
done
''',
    "ls": r'''
path="${@: -1}"
echo "drwx------+ 3 dev staff 96 30 nov 23:00 $path"
n=0
while IFS=$'\t' read -r p ace; do
  if [[ "$p" == "$path" ]]; then
    who="${ace%% *}"; rest="${ace#* }"
    # macOS affiche « read » sous le nom « list » pour un dossier
    [[ -d "$p" ]] && rest="${rest/list,search,read,/list,search,}"
    echo " $n: user:$who $rest"; n=$((n+1))
  fi
done < "$ACL_DB"
''',
    "penny-lancer": 'echo "LANCER $*"',
}


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    od = home / "Library" / "CloudStorage" / "OneDrive-Personnel"
    (od / "Administratif" / "Impots" / "2025").mkdir(parents=True)
    (od / "Administratif" / "Impots" / "avis.pdf").write_text("x")
    (od / "Photos").mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        f = bin_dir / name
        f.write_text("#!/usr/bin/env bash\n" + body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    db, log = tmp_path / "acl.db", tmp_path / "acl.log"
    db.write_text("")
    log.write_text("")
    e = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}",
             ACL_DB=str(db), ACL_LOG=str(log), PENNY_LANCER=str(bin_dir / "penny-lancer"))
    return {"env": e, "home": home, "od": od, "db": db, "log": log}


def run(env, *args):
    return subprocess.run(["bash", str(SCRIPT), *args], env=env["env"],
                          capture_output=True, text=True)


def acl(env):
    rows = [line.split("\t") for line in env["db"].read_text().splitlines() if line]
    return {(Path(p), a) for p, a in rows}


READ = "penny allow list,search,read,readattr,readextattr,file_inherit,directory_inherit"
SEARCH = "penny allow search"


def test_ajouter_pose_search_au_dessus_et_lecture_sur_le_dossier(env):
    target = env["od"] / "Administratif" / "Impots"
    r = run(env, "ajouter", "Administratif/Impots")
    assert r.returncode == 0, r.stderr
    got = acl(env)
    home = env["home"]
    for p in [home, home / "Library", home / "Library/CloudStorage", env["od"],
              env["od"] / "Administratif"]:
        assert (p, SEARCH) in got
        assert (p, READ) not in got          # niveaux au-dessus : jamais listables
    for p in [target, target / "2025", target / "avis.pdf"]:
        assert (p, READ) in got
    assert (env["od"] / "Photos", SEARCH) not in got  # dossier voisin intact
    assert "LANCER onedrive check " + str(target) in r.stdout
    assert "penny-lancer dossiers" in r.stdout


def test_ajouter_est_idempotent(env):
    run(env, "ajouter", "Administratif/Impots")
    before = env["log"].read_text()
    r = run(env, "ajouter", "Administratif/Impots")
    assert r.returncode == 0
    assert env["log"].read_text() == before   # aucun chmod de plus
    assert "déjà lisible" in r.stdout


def test_chemins_acceptes(env):
    assert run(env, "ajouter", str(env["od"] / "Administratif")).returncode == 0
    assert run(env, "ajouter", "~/Library/CloudStorage/OneDrive-Personnel/Photos/").returncode == 0


@pytest.mark.parametrize("arg,msg", [
    ("../Photos", "interdits"),
    ("Administratif/../..", "interdits"),
    ("Inexistant", "introuvable"),
    ("/tmp", "pas dans un OneDrive"),
])
def test_refus(env, arg, msg):
    r = run(env, "ajouter", arg)
    assert r.returncode != 0 and msg in r.stderr
    assert acl(env) == set()                  # rien n'a été modifié


def test_refus_racine_entiere(env):
    r = run(env, "ajouter", str(env["od"]))
    assert r.returncode != 0 and "racine OneDrive entière" in r.stderr
    assert acl(env) == set()


def test_refus_sous_penny_ou_root(env):
    for body in ['case "$1" in -un) echo penny ;; -u) echo 502 ;; esac',
                 'case "$1" in -un) echo root ;; -u) echo 0 ;; esac']:
        (Path(env["env"]["PATH"].split(":")[0]) / "id").write_text("#!/usr/bin/env bash\n" + body)
        r = run(env, "ajouter", "Administratif")
        assert r.returncode != 0
    assert acl(env) == set()


def test_elements_refuses_signales(env):
    (env["od"] / "Administratif" / "refuse.pdf").write_text("x")
    r = run(env, "ajouter", "Administratif")
    assert r.returncode == 0
    assert "1 élément(s) refusé(s)" in r.stdout and "Toujours conserver" in r.stdout


def test_reparer_ne_duplique_pas(env):
    run(env, "ajouter", "Administratif")
    (env["od"] / "Administratif" / "nouveau").mkdir()
    r = run(env, "ajouter", "Administratif", "--reparer")
    assert r.returncode == 0
    rows = [l for l in env["db"].read_text().splitlines()
            if l.startswith(str(env["od"] / "Administratif") + "\t")]
    assert rows == [f"{env['od'] / 'Administratif'}\t{READ}"]
    assert (env["od"] / "Administratif" / "nouveau", READ) in acl(env)


def test_voir_et_retirer(env):
    run(env, "ajouter", "Administratif/Impots")
    r = run(env, "voir")
    assert "~/Library/CloudStorage/OneDrive-Personnel/Administratif/Impots" in r.stdout
    assert "Photos" not in r.stdout
    r = run(env, "retirer", "Administratif/Impots")
    assert r.returncode == 0 and "Lecture retirée" in r.stdout
    assert not any(a == READ for _, a in acl(env))
    assert "Impots" not in run(env, "voir").stdout
    assert "rien à retirer" in run(env, "retirer", "Administratif/Impots").stdout

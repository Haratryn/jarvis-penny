"""Ligne de commande de Penny (incrément 1 : analyse d'un dossier OneDrive, en lecture seule)."""
from __future__ import annotations

import argparse
import os
import pwd
import sqlite3
import subprocess
import sys

from . import db
from .config import Config, load_config
from .extract import LocalExtractor
from .llm import LLMError, Ollama
from .localfolder import LocalFolderSource
from .onedrive import OneDriveError, RcloneOneDrive
from .pipeline import InventoryAborted, Scanner
from .progress import Progress
from .report import diag_text, status_text
from .search import Searcher, cards_listing

READONLY_SCOPES = "Files.Read offline_access"


def installed_version() -> str:
    """Version et commit déployé (dossier /opt/penny/releases/<commit>)."""
    from pathlib import Path
    from . import __version__
    for part in Path(__file__).resolve().parts:
        if len(part) == 12 and all(c in "0123456789abcdef" for c in part):
            return f"{__version__} (commit {part})"
    return f"{__version__} (développement)"


def current_account() -> str:
    """Compte réel du processus (identifiant effectif), pas les variables USER/LOGNAME,
    qu'un su peut laisser au nom de l'appelant et que n'importe qui peut modifier."""
    return pwd.getpwuid(os.geteuid()).pw_name


def _guard_account() -> None:
    account = current_account()
    if os.environ.get("PENNY_ALLOW_ANY_USER") != "1" and account != "penny":
        sys.exit(f"Penny doit tourner sous le compte « penny » (compte actuel : {account}). "
                 "Lancer d'abord : su - penny. "
                 "C'est ce qui empêche les autres programmes, dont Claude, de lire ses données.")


def _source(cfg: Config, conn=None):
    if cfg.source == "local":
        return LocalFolderSource(cfg.local_root, conn or db.connect(cfg.db_path), cfg.max_file_mb)
    if cfg.source == "rclone":
        return RcloneOneDrive(cfg.rclone_bin, cfg.rclone_remote, cfg.rclone_config, cfg.rclone_password_command)
    sys.exit(f"PENNY_SOURCE inconnu : {cfg.source} (attendu : local ou rclone)")


def canonical_root(cfg: Config, root: str) -> str:
    """Forme unique d'un dossier (chemin complet sous la racine OneDrive) : « A TRIER »,
    « /Users/…/A TRIER » et « A TRIER/ » désignent le même dossier, donc la même mémoire."""
    from pathlib import PurePosixPath
    rel = LocalFolderSource(cfg.local_root, None).relative(root)
    return str(PurePosixPath(str(cfg.local_root)) / rel) if str(rel) != "." else str(cfg.local_root)


def unify_roots(cfg: Config) -> None:
    """Rattache à la forme unique les dossiers enregistrés sous une autre forme (versions
    antérieures). Ne fusionne jamais deux mémoires existantes : dans ce cas, rien n'est changé."""
    if not cfg.db_path.exists():
        return
    conn = db.connect(cfg.db_path)
    try:
        roots = {r[0] for r in conn.execute("SELECT DISTINCT root FROM items UNION "
                                            "SELECT DISTINCT root FROM folder_decisions")}
        for root in roots:
            try:
                canon = canonical_root(cfg, root)
            except OneDriveError:
                continue
            if canon == root:
                continue
            if canon in roots:
                print(f"Attention : « {root} » et « {canon} » ont chacun leur mémoire ; non fusionnés.",
                      file=sys.stderr)
                continue
            conn.execute("UPDATE items SET root = ? WHERE root = ?", (canon, root))
            conn.execute("UPDATE folder_decisions SET root = ? WHERE root = ?", (canon, root))
        conn.commit()
    finally:
        conn.close()


def cmd_etat(cfg: Config, args) -> None:
    """État d'un dossier en lignes clé=valeur, pour penny-go (aucun nom de fichier : transmissible).
    Fait un inventaire (noms, tailles, dates ; rien n'est lu)."""
    from .decisions import scope_counts
    from .pipeline import ScanReport
    if args.liste or not args.root:
        # Lu dans la base de Penny : aucun accès à OneDrive nécessaire (utile à la tâche de nuit).
        if not cfg.db_path.exists():
            return
        conn = db.connect(cfg.db_path, readonly=True)
        for (root,) in conn.execute("SELECT DISTINCT root FROM items WHERE gone = 0 ORDER BY root"):
            print(root)
        conn.close()
        return
    conn = db.connect(cfg.db_path)
    scanner = Scanner(conn, _source(cfg, conn), LocalExtractor(), None, cfg.cache_dir, cfg.markdown_dir,
                      cfg.max_file_mb)
    rep = ScanReport()
    try:
        scanner.inventory(args.root, rep, accept_gone=False)
    except InventoryAborted:
        print("acces=inventaire_abandonne")
        sys.exit(4)
    except OneDriveError:
        print("acces=refuse")
        sys.exit(3)
    counts = scope_counts(conn, args.root)
    scanner.ocr = False
    plain = len(scanner.pending(args.root))
    scanner.ocr, scanner.images = True, False
    with_ocr = len(scanner.pending(args.root))
    scanner.images = True
    with_images = len(scanner.pending(args.root))
    print("acces=ok")
    print(f"fichiers={rep.listed}")
    print(f"nouveaux={rep.new}")
    for scope in ("a_decider", "analyser", "inventaire", "ignorer"):
        print(f"{scope}={counts.get(scope, 0)}")
    print(f"a_traiter={plain}")
    print(f"a_traiter_ocr={with_ocr - plain}")
    print(f"a_traiter_images={with_images - with_ocr}")
    print(f"illisibles={rep.unreadable}")
    # Déjà traités, parmi les fichiers des dossiers à analyser (état actuel, contenu inchangé)
    done = dict(conn.execute(
        """SELECT CASE WHEN p.state = 'no_text' AND p.reason = 'image' THEN 'images_en_attente'
                       ELSE p.state END, COUNT(*)
           FROM items i JOIN processing p ON p.item_id = i.id AND p.hash = i.hash
           WHERE i.root = ? AND i.gone = 0 AND i.scope = 'analyser' GROUP BY 1""", (args.root,)).fetchall())
    print(f"deja_analyses={done.get('indexed', 0)}")
    print(f"deja_sans_texte={done.get('no_text', 0)}")
    print(f"deja_non_pris_en_charge={done.get('skipped', 0)}")
    print(f"images_en_attente={done.get('images_en_attente', 0)}")
    print(f"erreurs={done.get('error', 0)}")
    from .people import load as load_people, me
    print(f"identite={1 if me(load_people(conn)) else 0}")


def _llm(cfg: Config) -> Ollama:
    return Ollama(cfg.ollama_url, cfg.llm_model, cfg.embed_model)


def cmd_connect(cfg: Config, args) -> None:
    if cfg.source != "rclone":
        sys.exit("Source « dossier local » : aucune connexion à configurer (tutoriel, étape 11.3).")
    cfg.rclone_config.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.rclone_config.parent, 0o700)
    print(f"""Configuration de l'accès OneDrive en LECTURE SEULE (assistant rclone).
Fichier : {cfg.rclone_config}

Répondre ainsi :
  n) New remote — nom : {cfg.rclone_remote}
  Storage : onedrive — client_id et client_secret : laisser vides — region : global
  Edit advanced config? y — access_scopes : saisir exactement « {READONLY_SCOPES} »
    (si refusé : choisir « Read only access to all resources »)
  Les autres options avancées : laisser par défaut
  Use web browser to automatically authenticate? n
    → rclone affiche une commande « rclone authorize … » : la lancer dans VOTRE session
      (votre compte, avec navigateur), vérifier que Microsoft n'affiche que des droits de LECTURE,
      puis coller ici le jeton obtenu
  Type de compte : OneDrive (personnel)
  Puis : s) Set configuration password — choisir un mot de passe (configuration chiffrée)
""")
    env = dict(os.environ, RCLONE_CONFIG=str(cfg.rclone_config))
    subprocess.run([cfg.rclone_bin, "config"], env=env, check=False)
    if cfg.rclone_config.exists():
        os.chmod(cfg.rclone_config, 0o600)
    print("Vérification : penny onedrive check")


def cmd_check(cfg: Config, args) -> None:
    source = _source(cfg)
    if cfg.source == "local" and args.dossier:
        print(f"Diagnostic de « {args.dossier} » vu par penny (reste sur votre écran) :")
        rows = source.diagnose(args.dossier)
        for label, state in rows:
            print(f"  {label:<40} {state}")
        print("Attendu : « traversable seulement » pour les niveaux intermédiaires, "
              "« ok : traversable et lisible » pour le dossier choisi.")
        if not rows or not rows[-1][1].startswith("ok"):
            print(f"Pour corriger, depuis votre compte : penny-acces ajouter \"{args.dossier}\"")
        return
    print(source.check())
    print(f"Source : {cfg.source} — accès OneDrive : OK")


def cmd_scan(cfg: Config, args) -> None:
    conn = db.connect(cfg.db_path)
    scanner = Scanner(conn, _source(cfg, conn), LocalExtractor(), _llm(cfg), cfg.cache_dir, cfg.markdown_dir,
                      cfg.max_file_mb)
    progress = Progress(details=args.details)
    scanner.ocr = args.ocr
    scanner.images = not args.sans_images
    if args.ocr and args.sans_images:
        print("OCR activé pour les PDF scannés ; images laissées de côté (reprises par un passage --ocr).")
    elif args.ocr:
        print("OCR activé : les PDF scannés et les images des dossiers à analyser sont lus par Apple Vision.")
    print(f"Inventaire de « {args.root} »…")
    try:
        rep = scanner.scan(args.root, limit=args.limit, progress=progress, accept_gone=args.confirmer_disparitions)
    finally:
        progress.finish()
    print(f"Inventaire : {rep.listed} fichiers ({rep.new} nouveaux, {rep.changed} modifiés, "
          f"{rep.moved} déplacés ou renommés, {rep.gone} disparus)")
    from .decisions import scope_counts
    to_decide = scope_counts(conn, args.root).get("a_decider", 0)
    if to_decide:
        print(f"{to_decide} fichiers dans des dossiers à décider, non analysés : penny dossiers \"{args.root}\"")
    if rep.unreadable:
        print(f"Attention : {rep.unreadable} fichiers ou dossiers illisibles par penny (non comptés comme "
              "disparus) — voir penny onedrive check")
    print(f"Ce passage : {rep.processed} analysés, {rep.no_text} sans texte, {rep.skipped} ignorés, "
          f"{rep.errors} en erreur" + (f" {rep.error_codes}" if rep.error_codes else ""))
    print(f"Reste à traiter : {rep.remaining}" + (" — relancer la même commande pour continuer" if rep.remaining else ""))
    if not args.sans_echeances:
        from . import deadlines as D
        todo = len(D.candidates(conn, args.root))
        if todo:
            print(f"Échéances : examen de {todo} document(s)…")
            def show(n, total):
                if n == 1 or n % 25 == 0 or n == total:
                    print(f"  échéances [{n}/{total}]", flush=True)
            examined, found = D.search(conn, scanner.llm, args.root, show)
            print(f"Échéances : {examined} document(s) examiné(s), {found} échéance(s) trouvée(s)")
        print(f"Échéances dans les 60 jours : {D.count_upcoming(conn, 60)} (penny echeances)")


class _Quit(Exception):
    pass


CHOICES = {"a": "analyser", "i": "inventaire", "x": "ignorer"}


def _ask(prompt: str, allowed: str, default: str | None = None) -> str:
    """Entrée seule = réponse par défaut (affichée en majuscule dans la question)."""
    while True:
        answer = input(prompt).strip().lower()[:1]
        if not answer and default:
            return default
        if answer in allowed:
            return answer
        print(f"  Réponse attendue : {', '.join(allowed)}")


def _review(conn, decisions, root: str, parent: str, export, revoir: bool) -> None:
    from .decisions import A_DECIDER, LABELS, folder_stats, human_size, norm
    subs, loose = folder_stats(conn, root, parent)
    title = parent or "(dossier entier)"
    print(f"\n« {title} »")
    print(f"  {'N°':>3}  {'Sous-dossier':<34} {'Fichiers':>8} {'Taille':>9}  {'Types principaux':<28} {'Récent':<8} Décision")
    for n, s in enumerate(subs, 1):
        explicit = decisions.full.get(norm(s["folder"]))
        effective = decisions.for_folder(s["folder"])
        shown = LABELS[effective] + ("" if explicit or effective == A_DECIDER else " (hérité)")
        print(f"  {n:>3}  {s['name'][:34]:<34} {s['files']:>8} {human_size(s['size']):>9}  "
              f"{s['types'][:28]:<28} {s['latest']:<8} {shown}")
    if loose["files"]:
        print(f"  {'':>3}  {'(fichiers posés ici)':<34} {loose['files']:>8} {human_size(loose['size']):>9}  "
              f"{loose['types'][:28]:<28} {loose['latest']:<8} {LABELS[decisions.for_file(f'{parent}/x' if parent else 'x')]}")
    for n, s in enumerate(subs, 1):
        if not revoir and decisions.for_folder(s["folder"]) != A_DECIDER:
            continue
        c = _ask(f"Dossier {n} « {s['name']} » ({s['files']} fichiers) : [A]nalyser (Entrée), [i]nventaire seul, "
                 "[x] ignorer, [d]écider ses sous-dossiers, [p]lus tard, [q]uitter ? ", "aixdpq", default="a")
        if c == "q":
            raise _Quit
        if c in CHOICES:
            decisions.set(s["folder"], CHOICES[c])
            export()
        elif c == "d":
            _review(conn, decisions, root, s["folder"], export, revoir)
    loose_key = f"{parent}/x" if parent else "x"
    if loose["files"] and (revoir or decisions.for_file(loose_key) == A_DECIDER):
        c = _ask(f"Les {loose['files']} fichiers posés directement dans « {title} » : [A]nalyser (Entrée), "
                 "[i]nventaire seul, [x] ignorer, [p]lus tard, [q]uitter ? ", "aixpq", default="a")
        if c == "q":
            raise _Quit
        if c in CHOICES:
            decisions.set(parent, CHOICES[c], files_only=True)
            export()


def cmd_echeances(cfg: Config, args) -> None:
    from . import deadlines as D
    if args.fausse or args.reglee or args.chercher:
        conn = db.connect(cfg.db_path)
    else:
        if not cfg.db_path.exists():
            print("Aucune mémoire pour l'instant : penny scan d'abord.")
            return
        conn = db.connect(cfg.db_path, readonly=True)
    try:
        for ref, status, label in ((args.fausse, "fausse", "fausse : ne sera plus montrée"),
                                   (args.reglee, "reglee", "réglée")):
            if ref:
                done = D.mark(conn, ref, status)
                print(f"Noté, {label} : {done['what']}." if done else f"Aucune échéance « {ref} ».")
                return
        if args.chercher:
            examined, found = D.search(conn, _llm(cfg), None,
                                       lambda n, t: (n == 1 or n % 25 == 0 or n == t)
                                       and print(f"  échéances [{n}/{t}]", flush=True))
            print(f"{examined} document(s) examiné(s), {found} échéance(s) trouvée(s).")
        upcoming, past = D.listing(conn, horizon_days=round(args.mois * 30.5))
        today = D.today()

        def line(r):
            days = (r["due"] - today).days
            when = ("aujourd'hui" if days == 0 else f"dans {days} j" if days > 0 else f"il y a {-days} j")
            ref = r["id"] if isinstance(r["id"], str) else str(r["id"])
            out = (f"  [{ref}] {r['due']:%d/%m/%Y} ({when}) — {D.KIND_LABELS.get(r['kind'], r['kind'])} : "
                   f"{r['what']} — {r['people']}\n        {r['origin']}")
            if args.citations:
                out += f"\n        « {r['quote']} »"
            return out

        print(f"Échéances des {args.mois} prochains mois :" if upcoming else
              f"Aucune échéance dans les {args.mois} prochains mois.")
        for r in upcoming:
            print(line(r))
        if past:
            print("\nDéjà passées (12 derniers mois), non marquées réglées :")
            for r in past:
                print(line(r))
        waiting = len(D.candidates(conn))
        if waiting:
            print(f"\n{waiting} document(s) pas encore examiné(s) : ils le seront au prochain scan "
                  "(ou penny echeances --chercher).")
        print("\nCorriger : penny echeances --fausse N | --reglee N   (N = numéro entre crochets)")
    finally:
        conn.close()


def cmd_retenir(cfg: Config, args) -> None:
    """Faits déclarés : prioritaires sur les déductions tirées des documents."""
    from . import facts as F
    conn = db.connect(cfg.db_path)
    export_path = cfg.data_dir / "decisions" / "faits.md"
    try:
        if args.oublier is not None:
            print("Oublié (effacé, versions antérieures comprises)." if F.forget(conn, args.oublier)
                  else "Aucun fait avec ce numéro.")
        elif args.liste or not args.fait:
            facts, old = F.current(conn), F.history(conn)
            print("\n".join(f"  [{f.id}] {f.text} — le {f.date()}" for f in facts) or "  Aucun fait déclaré.")
            if old and args.liste:
                print("Remplacés :")
                print("\n".join(f"  [{f.id}] {f.text} — le {f.date()}, remplacé par [{f.replaced_by}]" for f in old))
            if not args.fait and not args.liste:
                print('Pour en ajouter : penny retenir "Mon club de basket est …"')
            return
        else:
            llm = _llm(cfg)
            replaces = list(args.remplace or [])
            if not replaces:
                for old in F.same_subject(conn, llm, args.fait):
                    try:
                        ans = input(f"Remplace-t-il « {old.text} » (le {old.date()}) ? [o/N] ").strip().lower()
                    except EOFError:
                        ans = ""
                    if ans.startswith(("o", "y")):
                        replaces.append(old.id)
            f = F.declare(conn, llm, args.fait, replaces)
            print(f"Retenu [{f.id}] : {f.text}" + (" (l'ancien est gardé dans l'historique)" if replaces else ""))
        F.export_markdown(conn, export_path)
    except ValueError as exc:
        sys.exit(f"Refusé : {exc}.")
    finally:
        conn.close()


def cmd_moi(cfg: Config, args) -> None:
    """Qui est « moi », qui sont les proches : proposé d'après les fiches, confirmé par l'utilisateur.
    Les noms restent sous le compte penny (base + penny-data/decisions/personnes.md)."""
    from . import people as P
    conn = db.connect(cfg.db_path)
    export_path = cfg.data_dir / "decisions" / "personnes.md"

    def done() -> None:
        P.export_markdown(conn, export_path)

    try:
        if args.oublier:
            n = P.forget(conn, args.oublier)
            print("Oublié." if n else "Personne de ce nom n'est déclarée.")
            return done()
        if args.nom:
            p = P.declare(conn, args.nom, "moi")
            print(f"Enregistré : {p.label()}.")
            return done()
        if args.proche:
            p = P.declare(conn, args.proche, args.lien or "proche")
            print(f"Enregistré : {p.label()}.")
            return done()
        if args.alias:
            myself = P.me(P.load(conn))
            if not myself:
                sys.exit("Déclarez-vous d'abord : penny moi")
            P.add_alias(conn, myself, args.alias)
            print(f"Ajouté : {args.alias} désigne aussi vous.")
            return done()
        people = P.load(conn)
        if args.liste:
            print("\n".join(f"  {p.label()}" + (f" — aussi : {', '.join(p.aliases)}" if p.aliases else "")
                            for p in people) or "  Aucune personne déclarée.")
            return
        _moi_interactive(conn, P)
        done()
    except ValueError as exc:
        sys.exit(f"Refusé : {exc}.")
    finally:
        conn.close()


def _moi_interactive(conn, P) -> None:
    def ask(prompt: str) -> str:
        try:
            return input(prompt).strip()
        except EOFError:
            return ""

    myself = P.me(P.load(conn))
    cands = P.candidates(conn)
    if myself:
        print(f"Vous êtes enregistré comme : {myself.name}.")
    else:
        if cands:
            print("Personnes les plus citées dans vos documents (une fois par document) :")
            for n, (name, count) in enumerate(cands, 1):
                print(f"  {n}) {name} — {count} document(s)")
            print("Penny propose la première ; un proche peut avoir plus de documents que vous.")
        answer = ask("Qui êtes-vous ? [Entrée = 1, un numéro, ou votre prénom et nom] : " if cands
                     else "Votre prénom et nom : ")
        if not answer and cands:
            answer = "1"
        if answer.isdigit() and cands and 1 <= int(answer) <= len(cands):
            answer = cands[int(answer) - 1][0]
        if not answer:
            print("Rien n'a été enregistré.")
            return
        myself = P.declare(conn, answer, "moi")
        print(f"Enregistré : {myself.label()}.")
        cands = P.candidates(conn)
    if not cands:
        return
    print("\nProches (conjoint, enfants…) : leurs documents ne vous seront plus attribués.")
    print("Vous ne savez pas qui c'est ? « v » montre les documents qui le citent ; Entrée le laisse de côté")
    print("(rien n'est enregistré, ses documents restent « titulaire non identifié »).")
    stop = False
    for name, count in cands:
        while True:
            link = ask(f"  {name} ({count} doc.) — lien [conjoint, fils… ; v = voir ; Entrée = passer ; q = fin] : ")
            if link.lower() != "v":
                break
            for path, title in P.documents_citing(conn, name):
                print(f"      {path}" + (f" — {title}" if title else ""))
        if link.lower() == "q":
            stop = True
        elif link:
            print(f"  Enregistré : {P.declare(conn, name, link).label()}.")
        if stop:
            break
    print("Autres proches à tout moment : penny moi --proche \"Prénom Nom\" --lien fils")


def cmd_dossiers(cfg: Config, args) -> None:
    """Décider, dossier par dossier, ce que Penny peut analyser. Rien n'est lu pour décider :
    les chiffres affichés viennent du seul inventaire (noms, tailles, dates)."""
    from .decisions import LABELS, Decisions, apply_scope, export_markdown, norm
    conn = db.connect(cfg.db_path)
    export_path = cfg.data_dir / "decisions" / "dossiers.md"
    decisions = Decisions(conn, args.root)

    def export() -> None:
        apply_scope(conn, args.root, decisions)
        export_markdown(conn, export_path)

    if args.decider:
        folder, choice = args.decider
        choice = {"annuler": None, "analyser": "analyser", "inventaire": "inventaire", "ignorer": "ignorer"}.get(choice, "?")
        if choice == "?":
            sys.exit("Décision attendue : analyser, inventaire, ignorer ou annuler")
        decisions.set(folder, choice, files_only=args.fichiers_seulement)
        export()
        print(f"« {norm(folder) or '(dossier entier)'} » : {LABELS[choice] if choice else 'décision annulée'}")
        return
    if args.liste:
        rows = conn.execute("SELECT folder, files_only, decision, decided_at FROM folder_decisions WHERE root = ? "
                            "ORDER BY folder", (args.root,)).fetchall()
        for r in rows:
            print(f"  {LABELS[r['decision']]:<16} {r['folder'] or '(dossier entier)'}"
                  + (" (fichiers seulement)" if r["files_only"] else "") + f"  — {r['decided_at'][:10]}")
        print(f"{len(rows)} décisions. Journal lisible : {export_path}")
        return

    print(f"Inventaire de « {args.root} » (noms, tailles, dates : rien n'est lu)…")
    scanner = Scanner(conn, _source(cfg, conn), LocalExtractor(), None, cfg.cache_dir, cfg.markdown_dir,
                      cfg.max_file_mb)
    from .pipeline import ScanReport
    scanner.inventory(args.root, ScanReport(), accept_gone=False)
    try:
        if decisions.for_folder("") == "a_decider" or args.revoir:
            c = _ask("Pour le dossier entier : [a]nalyser tout, [i]nventaire seul, [x] ignorer, "
                     "ou [D]écider sous-dossier par sous-dossier (Entrée) ? ", "aixd", default="d")
            if c in CHOICES:
                decisions.set("", CHOICES[c])
                export()
                print("Décision enregistrée. Pour affiner plus bas : penny dossiers \"<dossier>\" --revoir")
                return
        _review(conn, decisions, args.root, args.sous or "", export, args.revoir)
    except (_Quit, EOFError, KeyboardInterrupt):
        print("\nArrêt : les décisions déjà prises sont enregistrées.")
    export()
    print(f"\nJournal des décisions : {export_path}")
    print(status_text(conn, args.root))


def cmd_doublons(cfg: Config, args) -> None:
    """Rapport en lecture seule : rien n'est déplacé ni supprimé."""
    from .decisions import human_size
    from .duplicates import all_groups, summary
    conn = db.connect(cfg.db_path, readonly=True)
    groups = all_groups(conn, args.root, args.seuil)
    if args.type:
        groups = [g for g in groups if g.kind == args.type]
    titles = {"identiques": "COPIES IDENTIQUES (certain)",
              "probables": "MÊME DOCUMENT, FORMES DIFFÉRENTES (probable)",
              "indices": "MÊME NOM ET MÊME TAILLE (indice, contenu non lu)"}
    for kind in ("identiques", "probables", "indices"):
        part = [g for g in groups if g.kind == kind]
        if not part:
            continue
        print(f"\n== {titles[kind]} : {len(part)} groupes ==")
        for n, g in enumerate(sorted(part, key=lambda g: -g.wasted), 1):
            print(f"\n  Groupe {n} — {g.proof} — {human_size(g.wasted)} en trop")
            for m in sorted(g.members, key=lambda m: m["mtime"]):
                print(f"    {m['mtime'][:10]}  {human_size(m['size']):>9}  {m['root'].strip('/')}/{m['path']}")
    print("\nRésumé (sans nom, transmissible) :")
    stats = summary(groups)
    if not stats:
        print("  aucun doublon repéré dans le périmètre.")
    for kind, (n, files, wasted) in stats.items():
        print(f"  {kind:<10} {n:>5} groupes, {files:>6} fichiers, {human_size(wasted)} en trop")
    print("Rien n'a été modifié. Les doublons probables et les indices sont des hypothèses à vérifier.")
    print("Périmètre : fichiers des dossiers non ignorés ; « probables » : documents analysés seulement.")


def cmd_status(cfg: Config, args) -> None:
    print(status_text(db.connect(cfg.db_path, readonly=True), args.root))


def cmd_docs(cfg: Config, args) -> None:
    state = "error" if args.erreurs else "skipped" if args.ignores else None
    rows = cards_listing(db.connect(cfg.db_path, readonly=True), args.root, args.type, args.sans_texte, state,
                         args.ext)
    for r in rows:
        if r["state"] in ("error", "skipped", "no_text"):
            why = r["reason"] or ""
            print(f"{'':10}  {'(' + r['state'] + ')':<18} {r['root'].strip('/')}/{r['path']}")
            print(f"{'':12}{why}" + (f" : {r['detail']}" if r["state"] == "error" and r["detail"] else ""))
        elif r["doc_type"]:
            who = ", ".join(r["parties"][:3])
            print(f"{r['doc_date'] or '????-??-??'}  {r['doc_type'][:18]:<18} {r['title'] or ''}"
                  + (f" — {who}" if who else "") + f"\n            {r['root'].strip('/')}/{r['path']}")
        else:
            state = r["state"] or "en attente"
            print(f"{'':10}  {'(' + state + ')':<18} {r['root'].strip('/')}/{r['path']}")
    print(f"\n{len(rows)} fichiers.")
    by_ext: dict[str, int] = {}
    for r in rows:
        by_ext[r["ext"] or "(aucune)"] = by_ext.get(r["ext"] or "(aucune)", 0) + 1
    if len(by_ext) > 1:
        print("Par extension : " + ", ".join(f"{e} {n}" for e, n in sorted(by_ext.items(), key=lambda x: -x[1])))


def cmd_ask(cfg: Config, args) -> None:
    ans = Searcher(db.connect(cfg.db_path, readonly=True), _llm(cfg)).ask(args.question, args.root)
    print(ans.text)
    if ans.facts:
        print("\nCe que vous avez déclaré :")
        for n, f in enumerate(ans.facts, 1):
            print(f"  [F{n}] {f.text} (le {f.date()})")
    if ans.sources:
        print("\nSources :")
        for n, s in enumerate(ans.sources, 1):
            print(f"  [{n}] {s.path}" + (f" ({s.doc_date})" if s.doc_date else ""))
    if ans.related:
        print("\nDocuments qui en parlent peut-être (à ouvrir pour vérifier) :")
        for s in ans.related:
            print(f"  - {s.path}" + (f" — {s.title}" if s.title else ""))
    print(f"\n{ans.perimeter}")
    if args.expliquer:
        print("\nExtraits trouvés par la recherche (écran seulement) :")
        print("\n".join(ans.trace) or "  aucun")
        print("\nRésumé transmissible (nombres seuls) : "
              + " ; ".join(f"{k}={v}" for k, v in ans.counts.items()))


def cmd_models_check(cfg: Config, args) -> None:
    """Teste les modèles avec un texte INVENTÉ : la sortie peut être transmise à Claude."""
    import time
    from .pipeline import CARD_SCHEMA, CARD_SYSTEM
    llm = _llm(cfg)
    sample = ("Facture n° 2026-001 du 2026-03-15. Fournisseur : Société Exemple. "
              "Client : Jean Fictif. Montant : 120,00 euros TTC.")
    tests = [
        (f"vecteurs ({cfg.embed_model})", lambda: llm.embed([sample]).shape[1]),
        (f"fiche JSON ({cfg.llm_model})", lambda: llm.chat_json(
            CARD_SYSTEM, f"Nom du fichier : exemple.pdf\n\n--- Début du document ---\n{sample}\n--- Fin ---",
            CARD_SCHEMA).get("doc_type")),
        (f"réponse ({cfg.llm_model})", lambda: llm.chat("Réponds en un mot.", "Dis OK.")[:20]),
    ]
    failed = False
    for label, test in tests:
        t = time.monotonic()
        try:
            result = test()
            print(f"  ok     {label:<32} {time.monotonic() - t:5.1f} s  → {result}")
        except LLMError as exc:
            failed = True
            print(f"  ÉCHEC  {label:<32} {exc}")
    print("Modèles OK." if not failed else "Modèles en échec : voir les lignes ci-dessus.")


def cmd_ocr_check(cfg: Config, args) -> None:
    """Teste l'OCR (Apple Vision) sur une image fabriquée avec un texte INVENTÉ : sortie transmissible."""
    import tempfile
    import time
    from pathlib import Path
    from PIL import Image, ImageDraw, ImageFont
    text = ["FACTURE N° 2026-042", "Date : 15/03/2026", "Société Exemple — Jean Fictif", "Total : 120,00 EUR TTC"]
    img = Image.new("RGB", (1400, 500), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:
        font = ImageFont.load_default()
    for n, line in enumerate(text):
        draw.text((60, 50 + n * 105), line, fill="black", font=font)
    with tempfile.TemporaryDirectory(prefix="penny-ocr-check-") as tmp:
        path = Path(tmp) / "exemple.png"
        img.save(path)
        t = time.monotonic()
        try:
            found = LocalExtractor()._ocr_text(path)
        except Exception as exc:  # message technique, sans donnée
            print(f"  ÉCHEC  OCR : {exc.__class__.__name__} : {exc}")
            return
        print(f"  ok     OCR Apple Vision : {time.monotonic() - t:.1f} s (premier appel : chargement compris)")
        t = time.monotonic()
        try:
            raw = LocalExtractor()._vision_raw(path)
            print(f"  ok     Apple Vision direct (repli) : {time.monotonic() - t:.1f} s, "
                  f"{len([l for l in raw.splitlines() if l.strip()])} lignes")
        except Exception as exc:
            print(f"  ÉCHEC  Apple Vision direct (repli) : {exc.__class__.__name__} : {exc}")
    print("  Texte reconnu :")
    for line in found.splitlines():
        if line.strip():
            print(f"    {line.strip()}")
    print("  Attendu : " + " / ".join(text))


def cmd_diag(cfg: Config, args) -> None:
    print(diag_text(db.connect(cfg.db_path, readonly=True), cfg.llm_model, cfg.embed_model))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="penny", description="Penny — seconde mémoire locale")
    parser.add_argument("--version", action="version", version=f"penny {installed_version()}")
    sub = parser.add_subparsers(dest="cmd", required=True)
    od = sub.add_parser("onedrive", help="accès OneDrive (lecture seule)")
    od_sub = od.add_subparsers(dest="action", required=True)
    od_sub.add_parser("connect", help="configurer l'accès (une fois)").set_defaults(func=cmd_connect)
    p = od_sub.add_parser("check", help="vérifier l'accès (et diagnostiquer un dossier)")
    p.add_argument("dossier", nargs="?", help="dossier à diagnostiquer, niveau par niveau")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("scan", help="inventorier et analyser un dossier OneDrive")
    p.add_argument("root", help="dossier OneDrive, ex. « Documents/Administratif »")
    p.add_argument("--limit", type=int, default=None, help="nombre maximal de fichiers à analyser ce passage")
    p.add_argument("--ocr", action="store_true",
                   help="lire aussi les PDF scannés et les images (Apple Vision, local) ; plus lent")
    p.add_argument("--sans-images", action="store_true",
                   help="avec --ocr : ne pas lire les images (photos surtout, lent) ; elles restent à reprendre")
    p.add_argument("--details", action="store_true",
                   help="afficher chaque document traité (chemin, résultat, durée) — pour votre écran seulement")
    p.add_argument("--confirmer-disparitions", action="store_true",
                   help="accepter qu'une grande partie des fichiers connus ait disparu")
    p.add_argument("--sans-echeances", action="store_true", help="ne pas chercher les échéances ce passage")
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("echeances", help="échéances à venir (expirations, renouvellements, garanties…)")
    p.add_argument("--mois", type=int, default=6, help="horizon en mois (6 par défaut)")
    p.add_argument("--fausse", metavar="N", help="l'échéance N est fausse : ne plus la montrer")
    p.add_argument("--reglee", metavar="N", help="l'échéance N est réglée (rythme : fait aujourd'hui)")
    p.add_argument("--chercher", action="store_true",
                   help="examiner maintenant les documents pas encore examinés (tous les dossiers)")
    p.add_argument("--citations", action="store_true", help="afficher la phrase source de chaque échéance")
    p.set_defaults(func=cmd_echeances)
    p = sub.add_parser("dossiers", help="décider quels dossiers analyser, garder en inventaire ou ignorer")
    p.add_argument("root", help="dossier OneDrive (le même que pour penny scan)")
    p.add_argument("--sous", help="commencer la revue à ce sous-dossier")
    p.add_argument("--revoir", action="store_true", help="redemander aussi les dossiers déjà décidés")
    p.add_argument("--liste", action="store_true", help="afficher les décisions enregistrées")
    p.add_argument("--decider", nargs=2, metavar=("SOUS_DOSSIER", "DECISION"),
                   help="décider sans question : analyser, inventaire, ignorer ou annuler ('' = dossier entier)")
    p.add_argument("--fichiers-seulement", action="store_true",
                   help="avec --decider : seulement les fichiers posés directement dans ce dossier")
    p.set_defaults(func=cmd_dossiers)
    p = sub.add_parser("doublons", help="rapport des doublons (lecture seule, rien n'est modifié)")
    p.add_argument("root", nargs="?", help="limiter à un dossier analysé")
    p.add_argument("--type", choices=["identiques", "probables", "indices"], help="un seul type")
    p.add_argument("--seuil", type=float, default=0.95,
                   help="similarité minimale pour « probables » (0 à 1, défaut 0,95)")
    p.set_defaults(func=cmd_doublons)
    p = sub.add_parser("status", help="état de l'analyse")
    p.add_argument("root", nargs="?")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("docs", help="inventaire des documents")
    p.add_argument("root", nargs="?")
    p.add_argument("--type", help="filtrer par type (facture, contrat…)")
    p.add_argument("--sans-texte", action="store_true", help="seulement les scans et photos sans texte")
    p.add_argument("--erreurs", action="store_true", help="seulement les fichiers en erreur, avec le détail")
    p.add_argument("--ignores", action="store_true", help="seulement les fichiers ignorés, avec la raison")
    p.add_argument("--ext", help="seulement cette extension, ex. .doc")
    p.set_defaults(func=cmd_docs)
    p = sub.add_parser("ask", help="poser une question")
    p.add_argument("question")
    p.add_argument("--root", help="limiter à un dossier analysé")
    p.add_argument("--expliquer", action="store_true",
                   help="montrer les extraits trouvés, écartés, donnés au modèle (écran seulement)")
    p.set_defaults(func=cmd_ask)
    p = sub.add_parser("retenir", help="retenir un fait que vous déclarez (prioritaire sur les documents)")
    p.add_argument("fait", nargs="?", help="ex. « Mon club de basket est … »")
    p.add_argument("--remplace", type=int, action="append", metavar="N", help="numéro du fait qu'il remplace")
    p.add_argument("--liste", action="store_true", help="faits en vigueur et historique")
    p.add_argument("--oublier", type=int, metavar="N", help="effacer le fait N (et ses versions antérieures)")
    p.set_defaults(func=cmd_retenir)
    p = sub.add_parser("moi", help="qui vous êtes, qui sont vos proches (proposé puis confirmé)")
    p.add_argument("--nom", help="votre prénom et nom")
    p.add_argument("--alias", help="un autre de vos noms (nom de naissance…)")
    p.add_argument("--proche", help="prénom et nom d'un proche")
    p.add_argument("--lien", help="avec --proche : conjoint, fils, fille, mère…")
    p.add_argument("--oublier", metavar="NOM", help="retirer une personne déclarée")
    p.add_argument("--liste", action="store_true", help="personnes déclarées")
    p.set_defaults(func=cmd_moi)
    mo = sub.add_parser("models", help="modèles locaux (Ollama)")
    mo_sub = mo.add_subparsers(dest="action", required=True)
    mo_sub.add_parser("check", help="tester les modèles avec un texte inventé").set_defaults(func=cmd_models_check)
    oc = sub.add_parser("ocr", help="OCR des scans et images (Apple Vision, local)")
    oc_sub = oc.add_subparsers(dest="action", required=True)
    oc_sub.add_parser("check", help="tester l'OCR sur une image au texte inventé").set_defaults(func=cmd_ocr_check)
    sub.add_parser("diag", help="rapport ANONYMISÉ (le seul à transmettre à Claude)").set_defaults(func=cmd_diag)
    p = sub.add_parser("etat", help="état d'un dossier en lignes clé=valeur (utilisé par penny-go)")
    p.add_argument("root", nargs="?")
    p.add_argument("--liste", action="store_true",
                   help="dossiers connus de Penny, un par ligne (penny-auto ; écran seulement)")
    p.set_defaults(func=cmd_etat)

    args = parser.parse_args(argv)
    _guard_account()
    cfg = load_config()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.data_dir, 0o700)
    try:
        if cfg.source == "local" and str(cfg.local_root) not in ("", "."):
            unify_roots(cfg)
            for attr in ("root", "dossier"):
                if getattr(args, attr, None):
                    setattr(args, attr, canonical_root(cfg, getattr(args, attr)))
        args.func(cfg, args)
    except (OneDriveError, LLMError, InventoryAborted) as exc:
        sys.exit(f"Erreur : {exc}")
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            sys.exit("Erreur : la base de Penny est occupée par une autre commande. Réessayer dans un instant.")
        raise
    except KeyboardInterrupt:
        sys.exit("\nInterrompu. Relancer la même commande reprend où elle s'était arrêtée.")


if __name__ == "__main__":
    main()

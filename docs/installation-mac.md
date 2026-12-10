# Tutoriel — installer le socle de Penny sur un Mac (prototype)

Validé le 08/11/2026 : MacBook Air M4, OrbStack + Docker 29.8.2, Ollama 0.40.5.

**Principe.** Penny tourne sous un compte macOS dédié `penny`, **standard (non
administrateur)**, isolé du compte du développeur. On le pilote depuis sa propre session
avec `su - penny` : la session graphique de `penny` ne sert qu'une fois, à l'étape 6.

Conventions : `$` = Terminal de **votre** compte ; `penny%` = terminal en tant que `penny`.
Coller les blocs **une commande à la fois** quand une commande change d'utilisateur
(`su`) : sinon les lignes suivantes partent dans le mauvais terminal.

---

## 1. Vérifier FileVault

Réglages Système → Confidentialité et sécurité → FileVault : activé.

```
$ fdesetup status
```
Attendu : `FileVault is On.`

## 2. Créer le compte `penny`

Réglages Système → Utilisateurs et groupes → Ajouter un utilisateur :
- Type : **Standard** (jamais Administrateur)
- Nom complet : `Penny` — Nom du compte : `penny`
- Mot de passe long et unique, rangé dans le gestionnaire de mots de passe
- **Pas d'identifiant Apple**, **pas d'ouverture de session automatique**

```
$ id -Gn penny
```
Attendu : **pas** de `admin` dans la liste (`staff everyone localaccounts _lpoperator …`).

## 3. Couper le partage de fichiers pour `penny`

Si `id -Gn penny` affiche des groupes `com.apple.sharepoint.group.N`, le Partage de fichiers
donne à `penny` l'accès à des dossiers partagés.
Réglages Système → Général → Partage → Partage de fichiers → (i) : le désactiver, ou retirer
`penny` (et « Tout le monde ») des dossiers partagés.

## 4. Cloisonner les dossiers personnels

Par défaut, tous les comptes sont dans le groupe `staff` et peuvent lister le dossier
personnel des autres (`drwxr-x---`). On ferme dans les deux sens :

```
$ chmod 700 ~
$ su - penny -c 'chmod 700 ~'
```
Vérification :
```
$ ls -ld ~ /Users/penny
$ ls /Users/penny
$ su - penny -c "ls $HOME"
```
Attendu : les deux dossiers en `drwx------` ; les deux `ls` → `Permission denied`.

## 5. Installer OrbStack (depuis votre compte, droits administrateur)

```
$ brew install orbstack
```
(ou télécharger l'appli sur orbstack.dev). Au premier lancement : choisir **Docker**
(pas Kubernetes, pas Linux), accepter la demande de mot de passe administrateur,
ignorer la création de compte OrbStack.

```
$ docker version
```
Attendu : `Context: orbstack`, `Server: … OS/Arch: linux/arm64`.

## 6. Autoriser OrbStack pour `penny` (seule étape en session graphique)

macOS protège certains dossiers par des autorisations (TCC) qui ne peuvent être accordées
que par un clic dans une session graphique. Sans cette étape, `orb start` depuis `su` échoue :

```
level=fatal msg="panic: missing TCC permission for data storage directory: permission denied"
```

1. Menu  → Fermer la session, se connecter en `penny`.
2. Lancer OrbStack, choisir **Docker**, cliquer **Autoriser** à chaque demande.
3. Si un mot de passe administrateur est demandé : saisir **vos** identifiants, ne jamais
   rendre `penny` administrateur.
4. **Fermer** la session `penny` (pas seulement la verrouiller) et revenir dans la vôtre.

## 7. Démarrer le Docker de `penny` depuis votre session

> Le Docker de `penny` **ne démarre pas automatiquement** sur le Mac (voir étape 10).
> **Après chaque redémarrage**, depuis votre compte :
> ```
> $ su - penny -c 'orb start'
> ```

```
$ su - penny
penny% orb start
penny% docker context use orbstack
penny% docker context inspect --format '{{.Endpoints.docker.Host}}'
penny% docker version --format '{{.Server.Version}}'
penny% docker run --rm hello-world
penny% orb config get k8s.enable
penny% exit
```
Attendu :
- contexte : `unix:///Users/penny/.orbstack/run/docker.sock` — **si le chemin n'est pas
  sous `/Users/penny/`, arrêter** : ce serait votre Docker ;
- version : `29.8.2` (ou la version figée du moment) ;
- `Hello from Docker!` ;
- `k8s.enable` : `false` (sinon `orb config set k8s.enable false`).

Vérifier que Docker survit à la fermeture du terminal :
```
$ su - penny -c "docker version --format '{{.Server.Version}}'"
```

## 8. Démarrer l'Ollama de `penny`

> Lancement manuel, une seule fois, pour valider. L'étape 10 arrête cette instance et confie
> Ollama à launchd.
>
> **Constaté le 08/11** : Ollama est installé par l'appli **Ollama.app** (téléchargée sur
> ollama.com) ; binaire `/Applications/Ollama.app/Contents/Resources/ollama`, lien
> `/usr/local/bin/ollama`. **Problème ouvert** : l'appli se met à jour seule, donc la version
> de `penny` n'est pas figée. À décider : couper la mise à jour automatique, ou passer à un
> binaire versionné installé par le script.

L'Ollama de votre compte occupe le port 11434 : celui de `penny` prend **11435**.
Les deux ne doivent pas charger de modèle en même temps (16 Go de mémoire).

```
$ su - penny
penny% export OLLAMA_HOST=127.0.0.1:11435
penny% nohup ollama serve > ~/ollama.log 2>&1 &
penny% sleep 3
penny% curl -s http://127.0.0.1:11435/api/version; echo
penny% lsof -nP -iTCP:11435 -sTCP:LISTEN
penny% ls -ld ~/.ollama
penny% disown
penny% exit
```
Attendu :
- `{"version":"0.40.5"}` ;
- `ollama … penny … TCP 127.0.0.1:11435 (LISTEN)` — **jamais** `*:11435` ;
- `/Users/penny/.ollama` appartient à `penny`.

Sans `disown`, zsh affiche `you have running jobs` au `exit` : taper `disown`, puis `exit`.

Vérifier depuis votre compte :
```
$ curl -s http://127.0.0.1:11435/api/version; echo
```

## 9. Vérification globale

> **Se fait après l'étape 11.** Il n'y a pas de copie du dépôt sous `penny` : Penny est
> déployée par votre compte dans `/opt/penny` (étape 11.2), non modifiable par `penny`.

Une fois l'étape 11.2 faite :
```
$ su - penny -c /opt/penny/current/scripts/install.sh
```
Attendu : toutes les lignes en `ok` (les lignes `info` sur Docker sont normales), puis `Prérequis OK.`

## 10. Démarrage automatique d'Ollama pour `penny`

**Principe.** `penny` n'ouvre jamais de session graphique : un LaunchAgent ne se lancerait pas.
On installe un **LaunchDaemon système** qui tourne sous l'identité `penny` (clé `UserName`) :

| Service | Lance | Comportement |
|---|---|---|
| `local.penny.ollama` | `ollama serve` sur `127.0.0.1:11435` | au démarrage, relancé automatiquement s'il s'arrête |

Avec FileVault, il démarre après le déverrouillage du disque (votre mot de passe au démarrage).

**Pourquoi pas Docker.** Testé le 08/11/2026 : OrbStack lancé par launchd échoue au démarrage
à froid (`missing TCC permission for data storage directory`). Ses données sont dans
`~/Library/Group Containers`, protégé par TCC, et l'autorisation de l'étape 6 ne vaut pas pour
launchd (même cas : issue OrbStack #2580, sans contournement). Le Mac sert au développement ;
le service 24 h/24 sera assuré par le PC Linux, où systemd démarre Docker nativement. On
accepte donc un `orb start` manuel après chaque redémarrage (étape 7).

**Sécurité.** Le plist est posé en `root:wheel 644` dans `/Library/LaunchDaemons`.
Le script refuse tout binaire que `penny` pourrait modifier, et le plist n'appelle
**aucun script du dépôt**. Sinon `penny` pourrait réécrire ce que launchd exécute.

**Installation**, depuis **votre** compte (administrateur), dans votre copie du dépôt :

```
$ cd ~/GIT/penny
$ git pull
$ cp -n config/machine.example.env config/machine.env   # si absent
$ sudo ./scripts/mac/install-services.sh
```
Le script trouve seul `ollama` dans les emplacements connus (appli dans `/Applications`,
Homebrew). En cas d'échec, renseigner `PENNY_OLLAMA_BIN` dans `config/machine.env`.
Il retire aussi l'ancien service `local.penny.orbstack` s'il est encore installé.

Attendu : `non modifiable par penny`, une ligne `root:wheel 644`, `installé, chargé`,
puis `Ollama répond sur 127.0.0.1:11435`.

État à tout moment : `./scripts/mac/install-services.sh --status`.
Journaux : `/Users/penny/Library/Logs/penny/` (lisibles par `penny` seulement).
Désinstallation : `sudo ./scripts/mac/install-services.sh --uninstall`.

### Tests

À faire dans l'ordre, **une commande à la fois** (un bloc collé derrière `sudo` ou `su` est avalé).

1. **Redémarrage à froid** — testé OK le 08/11 : redémarrer, déverrouiller, ouvrir **votre**
   session, **sans `su`** :
   ```
   $ curl -s http://127.0.0.1:11435/api/version; echo
   $ sudo lsof -nP -iTCP:11435 -sTCP:LISTEN
   ```
   Attendu : `{"version":"0.40.5"}` ; `ollama … penny … 127.0.0.1:11435`, **jamais** `*:11435`.
   > Un service n'est validé qu'après un vrai redémarrage : avant, il peut sembler marcher
   > parce que le programme tournait déjà.
2. **Relance d'Ollama** : `sudo pkill -u penny -f "ollama serve"`, attendre 15 s, relancer le `curl` → répond.
3. **Votre Ollama intact** : `curl -s http://127.0.0.1:11434/api/version` répond toujours.
4. **Plist non modifiable par penny** (doit **échouer**) :
   ```
   $ sudo -u penny touch /Library/LaunchDaemons/local.penny.ollama.plist
   ```
   Attendu : `Permission denied`.
5. **Garde-fou du script** (doit **échouer**) : `./scripts/mac/install-services.sh` sans `sudo`
   → `ERREUR : lancer avec sudo…`.
6. **Désinstallation** : `--uninstall`, redémarrer : `curl … 11435` ne répond plus. Puis réinstaller.

### Équivalent sur le PC IA (Linux, profil `linux-gpu`)

Rien de spécifique à Penny à installer : Ollama tourne dans Compose (`compose.yaml`),
systemd démarre Docker (`systemctl enable docker`) et la politique `restart: unless-stopped`
relance tous les conteneurs. Ce LaunchDaemon disparaît à la migration.

## 11. Penny, incrément 1 : analyser un dossier OneDrive (lecture seule)

**Ce que fait cette version.** Penny inventorie un dossier de votre OneDrive, en télécharge une
copie **sous le compte `penny`**, en extrait le texte et une fiche par document **avec le modèle
local**, puis répond à vos questions en citant ses sources. Rien n'est modifié dans OneDrive : le
jeton Microsoft ne donne que des droits de lecture.

**Séparation avec Claude (règle).** Les données réelles n'existent que sous `/Users/penny`.
Claude Code tourne sous votre compte : macOS l'empêche de les lire. Ne jamais lancer Claude Code
sous `penny`. La seule sortie à transmettre à Claude est `penny diag` (compteurs, sans aucun nom
de fichier ni contenu). Un problème sur un vrai document se reproduit avec un document inventé.

### 11.1 Outils (votre compte)

```
$ brew install uv
```
rclone n'est nécessaire que pour la source « rclone » (alternative, en fin d'étape 11.3).

### 11.2 Déployer Penny

Depuis votre copie du dépôt, à jour et sans modification en cours :
```
$ cd ~/GIT/penny && git pull
```
```
$ sudo ./scripts/mac/deploy-penny.sh
```
Attendu : `Penny <commit> installée dans /opt/penny/releases/…`, la configuration de `penny`
créée, puis `bge-m3 : prêt` et `qwen3:8b : prêt`. Le premier déploiement télécharge Python,
les dépendances et les modèles : compter plusieurs minutes.
Les déploiements suivants réutilisent l'environnement des dépendances tant que `uv.lock` ne
change pas (`dépendances inchangées : environnement … réutilisé`) : quelques secondes. Les
3 dernières versions sont conservées, les plus anciennes supprimées.

Vérification :
```
$ ls -ld /opt/penny/current/
$ su - penny -c /opt/penny/current/scripts/install.sh
$ su - penny -c 'penny status'
$ su - penny -c 'penny --version'
```
Attendu : propriétaire `root wheel` ; `Prérequis OK.` ; `Aucun dossier analysé.` ;
le commit affiché par `--version` est celui de `git -C ~/GIT/penny log --oneline -1`.

### 11.2 bis Le plus simple : l'assistant `penny-go`

Une fois Penny déployée (11.2), **une seule commande**, depuis votre compte :
```
$ penny-go                    # choisir le dossier dans un menu
$ penny-go "<dossier>"        # ou le donner directement (chemin complet, ~/…, ou relatif au OneDrive)
$ penny-go --tous             # tous les dossiers déjà ouverts à Penny, l'un après l'autre
```
Il vérifie et fait, dans l'ordre, **ce qui manque seulement**, en demandant avant chaque action
(Entrée = réponse proposée en majuscule) :

| Étape | Ce que fait `penny-go` | Détail |
|---|---|---|
| 1. Version | récupère la nouvelle version (`git pull`) et la déploie si besoin | 11.2 |
| 2. Modèles | propose de quitter l'Ollama de votre compte ; relance celui de Penny s'il ne répond pas | 10, 11.3 bis |
| 3. Dossiers | menu des dossiers déjà ouverts à Penny (`t` = tous, choix par défaut s'il y en a plusieurs), ou navigation dans le OneDrive ; **`*` = tous les dossiers du niveau affiché** (y compris à la racine du OneDrive), avec des numéros à exclure (papiers sensibles). Un dossier comprend toujours toute sa sous-arborescence | — |
| 4. Accès | `penny-acces ajouter … --discret` (ne dit rien si c'est déjà bon) | 11.3 |
| 5. Décisions | si des sous-dossiers ne sont pas décidés : **[T] toute la sous-arborescence** (par défaut ; les dossiers déjà ignorés ou en inventaire seul le restent), [r] revue sous-dossier par sous-dossier, [p] plus tard ; avec plusieurs dossiers, **[A] = tout analyser pour tous** sans redemander | 11.3 ter |
| 6. Analyse | une seule série de questions pour tous les dossiers, puis analyse de chacun avec du travail, l'un après l'autre (un dossier illisible est sauté) ; nombre de documents, durée estimée ; images (photos) laissées de côté sauf demande ; documents à texte d'abord, puis scans, puis images ; tout, ou un premier lot de 50 ; noms des fichiers à l'écran si vous le voulez | 11.4, 11.4 bis |
| 7. Questions | état du dossier ; si Penny ne sait pas qui vous êtes, propose `penny moi` ; puis questions jusqu'à une ligne vide | 11.5, 11.5 ter |

`Ctrl-C` à tout moment : relancer `penny-go` reprend là où on en était. Les sections suivantes
décrivent chaque étape à la main (dépannage, options). Testé sur simulation (bash 5) ; écrit pour
le bash 3.2 de macOS, **à confirmer sur le Mac**.

Les dossiers sont désormais enregistrés sous une **forme unique** (chemin complet) : « A TRIER »,
« /Users/…/A TRIER » et « A TRIER/ » désignent la même mémoire. Une base existante est rattachée
automatiquement, sans rien réanalyser ; deux mémoires déjà distinctes ne sont jamais fusionnées
(message « non fusionnés »).

### 11.3 Donner à `penny` l'accès aux seuls dossiers choisis

**Source retenue : le OneDrive synchronisé sur le Mac** (`~/Library/CloudStorage/OneDrive-…`).
Penny le lit sur place : **ni copie, ni réseau, ni jeton Microsoft**. C'est macOS qui limite
`penny` aux dossiers choisis, par des droits d'accès étendus (ACL). Testé le 18/11/2026.

Le déploiement (11.2) renseigne `PENNY_LOCAL_ROOT` avec votre dossier OneDrive local.

**1. Rendre les fichiers disponibles hors ligne.** Dans le Finder, clic droit sur le dossier à
analyser → **Toujours conserver sur cet appareil**. Sinon, les fichiers « à la demande » ne sont
pas réellement sur le disque et Penny les signalera en erreur.

**2-3. Donner l'accès à un dossier : `penny-acces`** (installé par le déploiement), depuis
**votre** compte, sans sudo :
```
$ penny-acces ajouter "<dossier>"
```
`<dossier>` : chemin complet, `~/…`, ou chemin relatif à la racine OneDrive (**ne jamais le
transmettre à Claude**). Le script s'adapte à la profondeur du dossier :
- droit `search` seul (traverser sans pouvoir lister) sur `~`, `~/Library`,
  `~/Library/CloudStorage`, la racine OneDrive et **chaque dossier intermédiaire** ; les niveaux
  déjà traversables ne sont pas retouchés ;
- lecture du dossier choisi et de tout son contenu
  (`list,search,read,readattr,readextattr,file_inherit,directory_inherit` : les fichiers ajoutés
  plus tard seront lisibles aussi) ;
- vérification immédiate par `penny-lancer onedrive check`, puis rappel de l'étape suivante
  (`penny-lancer dossiers`).

Relancer la même commande ne change rien (« déjà lisible »). Refusés : la racine OneDrive entière,
`..`, un dossier hors OneDrive, un lancement sous `penny` ou avec sudo. Aucun fichier n'est lu,
déplacé ni supprimé : seuls des droits sont posés.

Autres usages :
```
$ penny-acces voir                              # dossiers lisibles par Penny
$ penny-acces ajouter "<dossier>" --reparer     # réappliquer (éléments refusés, droits abîmés)
$ penny-acces retirer "<dossier>"               # retirer la lecture
```
Si des éléments sont refusés, ce sont en général des fichiers non téléchargés : clic droit →
« Toujours conserver sur cet appareil », puis `--reparer`.

Équivalent manuel (pour mémoire) : `chmod +a "penny allow search" <chaque niveau>` puis
`chmod -R +a "penny allow list,search,read,readattr,readextattr,file_inherit,directory_inherit" "<dossier>"`.
Format de `ls -led` et affichage de `read` en `list` sur les dossiers : **documentés** (man chmod,
ls) ; détection par le script **testée sur simulation**, à confirmer sur le Mac.

**4. Autoriser l'application de terminal à lire OneDrive (protection macOS, TCC).** macOS protège
les dossiers des fournisseurs cloud et attribue l'accès à l'application qui lance la commande —
votre Terminal, même à travers `su - penny`. Réglages Système → Confidentialité et sécurité →
Fichiers et dossiers → votre application de terminal : autoriser l'accès aux fichiers de OneDrive
(ou accepter la demande « … souhaite accéder aux fichiers gérés par OneDrive » au premier scan).
Sans cela, l'erreur est `Operation not permitted` (errno 1) alors que les droits sont bons.
> Conséquence prévisible : un scan lancé automatiquement (launchd, sans terminal) sera bloqué de la
> même façon. À traiter avec l'actualisation périodique (incrément 2).

**5. Vérifier**, depuis votre compte :
```
$ su - penny -c 'penny onedrive check'
$ su - penny -c 'find "<dossier>" -type f | wc -l'
```
Attendu : `Source : local — accès OneDrive : OK`, puis un nombre de fichiers.
En cas de refus sur un dossier, diagnostic niveau par niveau (affiché chez vous seulement) :
```
$ su - penny -c 'penny onedrive check "<dossier>"'
```
Attendu : « traversable seulement » pour la racine et les dossiers intermédiaires, « ok :
traversable et lisible » pour le dossier choisi. Un niveau « NON traversable » manque du droit
`search` ; « INTROUVABLE » signale un nom différent (accents, espaces, majuscules).
Le dossier se donne relatif à la racine OneDrive, ou en chemin complet `/Users/<vous>/Library/…`
(pas `~/…`, qui désignerait le dossier de `penny`).
Un dossier non autorisé doit rester illisible :
```
$ su - penny -c 'ls ~/Library/CloudStorage/OneDrive-*/'
```
Attendu : `Permission denied` (penny peut traverser, pas lister).

**Retirer un accès** : `penny-acces retirer "<dossier>"`.
**Voir les droits** : `ls -led "<dossier>"`.

> Les papiers sensibles (identité, santé…) : il suffit de ne pas donner l'accès à leur dossier.

#### Alternative : source rclone (accès par Internet, lecture seule)

À n'utiliser que si le OneDrive n'est pas synchronisé sur le Mac. `brew install rclone`, puis dans
`/Users/penny/.config/penny/penny.env` : `PENNY_SOURCE=rclone`, et :
```
$ su - penny
penny% penny onedrive connect
```
Penny rappelle les réponses à donner à l'assistant rclone (nom `penny-onedrive`, `access_scopes`
= `Files.Read offline_access`, autorisation par `rclone authorize` lancé dans votre session,
configuration chiffrée). Limite : Microsoft ne propose aucun droit limité à un dossier pour un
compte personnel ; le jeton peut lire tout le OneDrive.

### 11.3 bis Tester les modèles

```
$ su - penny -c 'penny models check'
```
Teste les vecteurs, la fiche JSON et une réponse avec un **texte inventé** : la sortie peut être
transmise à Claude. Attendu : trois lignes `ok` avec leur durée, puis `Modèles OK.`
En cas d'`ÉCHEC`, la ligne donne la raison d'Ollama (mémoire insuffisante, modèle absent…).
Rappel : l'Ollama de votre compte (port 11434) et celui de `penny` se partagent les 16 Go ;
quitter l'appli Ollama de votre compte pendant les analyses.

### 11.3 bis-2 Lancer Penny depuis votre compte : `penny-lancer` (recommandé)

**Constaté et vérifié le 19/11/2026** : OneDrive décharge parfois la liste du contenu des dossiers
(veille, synchronisation). Seul votre compte peut la faire recharger ; pour `penny`, macOS répond
alors `Operation not permitted` (le diagnostic affiche « BLOQUÉ … TCC »). Parcourir le dossier
depuis votre compte rétablit l'accès.

`penny-lancer` le fait pour vous, **depuis votre compte** (pas de `su`) :
```
$ penny-lancer dossiers "<dossier>"
$ penny-lancer scan "<dossier>" --limit 50 --details
$ penny-lancer status
```
1. parcourt les dossiers passés en argument sous votre compte (listes seulement, aucun fichier lu) ;
2. lance la commande sous `penny` (`sudo` : votre mot de passe) ;
3. pendant la commande, refait ce parcours toutes les 10 minutes et empêche la mise en veille.

Sous `penny` (`su - penny`), les commandes `penny …` restent utilisables quand l'accès est bon.

### 11.3 ter Décider quels dossiers analyser

**Penny ne lit rien dans un dossier sans votre accord.** Pour chaque dossier : *Analyser* (lu et
analysé), *Inventaire seul* (noms, tailles, dates : à archiver ou sans intérêt, rien n'est lu),
*Ignorer* (Penny ne le parcourt même pas). Sans décision : *à décider*, rien n'est lu.
Une décision vaut pour les sous-dossiers, sauf décision plus précise.

```
penny% penny dossiers "<dossier>"
```
Penny inventorie (sans rien lire), affiche les sous-dossiers avec leur nombre de fichiers, leur
taille, leurs types principaux et leur date la plus récente, puis demande :
`[A]nalyser (Entrée), [i]nventaire seul, [x] ignorer, [d]écider ses sous-dossiers, [p]lus tard, [q]uitter`.
Entrée seule = Analyser (pour le dossier entier, Entrée = décider sous-dossier par sous-dossier).
Chaque réponse est enregistrée aussitôt : on peut s'arrêter et reprendre.

- `penny dossiers "<dossier>" --revoir` : redemander aussi les dossiers déjà décidés ;
- `penny dossiers "<dossier>" --sous "<sous-dossier>"` : commencer plus bas ;
- `penny dossiers "<dossier>" --liste` : décisions enregistrées ;
- `penny dossiers "<dossier>" --decider "<sous-dossier>" ignorer` (ou `analyser`, `inventaire`,
  `annuler`) : sans question.

Journal lisible des décisions : `/Users/penny/penny-data/decisions/dossiers.md`.
Changer d'avis ne supprime rien : un dossier repassé en *Analyser* retrouve ses analyses.
Une décision est liée au chemin : un dossier renommé dans OneDrive sera redemandé.

### 11.4 Premier passage

**Avant de lancer** : écrire pour vous seul (pas dans le dépôt, pas à Claude) **10 questions** dont
vous connaissez la réponse dans ce dossier, dont **2 sans réponse**. C'est le critère de réussite.

```
penny% penny scan "Chemin/Du/Dossier" --limit 50     # relatif à la racine OneDrive
penny% penny status
```
- L'inventaire complet s'affiche tout de suite ; 50 fichiers au plus sont analysés à chaque passage.
  Relancer la même commande pour continuer (ou sans `--limit` pour tout faire).
- `Ctrl-C` à tout moment : la commande suivante reprend où elle s'était arrêtée.
- Pendant le scan, une ligne d'avancement se met à jour, sans aucun nom de fichier (copiable telle
  quelle) : `[12/50] — .pdf : fiche (modèle local) — écoulé 4 min 10 s — moyenne 21 s/doc — reste
  ~13 min — analysés 9, sans texte 2, ignorés 1, erreurs 0`.
- Depuis un autre terminal, pendant le scan : `su - penny -c 'penny status'`.
- `penny scan "<dossier>" --details` : une ligne par document traité (chemin, résultat, type et
  date trouvés, durée). **Pour votre écran seulement** : ces lignes contiennent les noms des fichiers,
  ne pas les transmettre à Claude.
- Le premier PDF déclenche le téléchargement des modèles de Docling (une fois).
- Avec la source locale, aucun fichier n'est copié : Penny lit sur place et ne garde que le
  texte extrait (Markdown) et sa mémoire, sous `/Users/penny/penny-data`.
- `penny status` indique combien de fichiers sont **sans texte** (scans, photos) : ils sont listés,
  en attente d'OCR (incrément ultérieur).

### 11.5 Utiliser

```
penny% penny docs                       # inventaire : date, type, titre, personnes, chemin
penny% penny docs --type facture
penny% penny docs --sans-texte          # scans et photos non lus
penny% penny docs --erreurs             # fichiers en erreur, avec le détail (à garder pour vous)
penny% penny docs --ignores             # fichiers ignorés et pourquoi
penny% penny docs --ignores --ext .doc  # filtrer par extension ; récapitulatif par extension en fin de liste
penny% penny docs --ignores | less      # parcourir une longue liste (q pour quitter)
penny% penny ask "Où est mon attestation d'assurance habitation ?"
penny% penny diag                       # rapport anonymisé, le seul à transmettre à Claude
```
Chaque réponse cite ses sources (`[1]`, `[2]`… avec le chemin OneDrive) et rappelle le périmètre :
« N documents analysés sur M ». Une citation qui ne correspond à aucun extrait retrouvé est retirée.

### 11.4 ter Formats lus et vitesse (08/12)

D'après le `diag` du 08/12 (extraction : 15 s par PDF en moyenne, jusqu'à 7 min ; fiche : 28 s) :
- **PDF avec une couche texte** : le texte est lu directement (pypdfium2, déjà installé avec
  Docling), en moins d'une seconde. Docling n'est utilisé que si ce texte manque ou est illisible
  (police mal encodée) : mise en page plus soignée (tableaux), mais bien plus lent. Testé sur un PDF
  inventé ; gain réel à mesurer avec `penny diag` (ligne `extract`).
- **Anciens formats** `.doc`, `.odt`, `.rtf` : convertis par `textutil`, intégré à macOS (rien à
  installer) ; `.rst` lu comme du texte. Les fichiers de ces formats ignorés par une version
  précédente sont repris automatiquement au passage suivant.
- Restent ignorés : code et journaux (`.sh`, `.log`, `.js`, `.php`, `.css`…), vidéos, fichiers
  graphiques. Conseil : mettre les dossiers de code ou de sauvegarde de site en *Inventaire seul*.
- Un document refusé par le modèle de vecteurs (`/api/embed`, « /tokenize: EOF ») est repris
  morceau par morceau ; un morceau toujours refusé reste trouvable par les mots (`diag` : « Passages
  sans vecteur »).

### 11.4 bis Lire les scans et les photos (OCR)

**Outil** : Apple Vision, l'OCR intégré à macOS, **local** (puce du Mac), via Docling (`ocrmac`).
Langues : français et anglais. Les photos HEIC de l'iPhone sont d'abord converties par `sips`
(intégré à macOS). Documenté : Docling prend en charge `ocrmac` (`OcrMacOptions`, langues au format
macOS). Testé hors Mac : la logique de Penny (faux moteur OCR). À mesurer : vitesse et qualité réelles.

Le déploiement qui suit cette version réinstalle les dépendances une fois (ajout d'`ocrmac`).

Test, avec une image au texte inventé (sortie transmissible) :
```
$ penny-lancer ocr check
```
Attendu : `ok OCR Apple Vision`, puis les quatre lignes du texte inventé reconnues.

Utilisation : le premier passage reste sans OCR (rapide) ; ensuite
```
$ penny-lancer scan "<dossier>" --ocr --limit 20 --details
```
reprend **seulement** les PDF sans texte et les images des dossiers *à analyser*.
Méthode (corrigée le 20/11 après une carte d'identité scannée classée « illisible ») : Docling avec
Apple Vision en **page entière** (sinon le texte situé dans une zone classée « image » est écarté) ;
si le résultat reste trop maigre, **Apple Vision directement**, page par page, texte brut remis dans
l'ordre de lecture. Les fichiers classés « illisibles » par la première version sont retentés une fois. Une image où l'OCR
trouve trop peu de texte est une photo : classée « photo (OCR : pas de texte) », jamais reprise.
Pour éviter d'OCRiser des milliers de photos de vacances : `--sans-images` (les PDF scannés sont
lus, les images attendent un passage `--ocr` ordinaire ; rien n'est perdu), ou mettre leurs dossiers
en *Inventaire seul* avec `penny-lancer dossiers "<dossier>" --revoir`. `penny-go` laisse les images
de côté par défaut. Ordre de traitement : documents à texte, puis scans, puis images.
Constaté le 02/12 : dans un dossier riche en photos, 133 « sans texte » sur 163 fichiers traités en
1 h 19 (71 s par fichier en moyenne).

### 11.5 bis Doublons (lecture seule)

```
$ penny-lancer doublons
$ penny-lancer doublons "<dossier>" --type identiques
$ penny-lancer doublons --seuil 0.97
```
Rapport en **lecture seule** : rien n'est déplacé ni supprimé. Trois niveaux de preuve :

| Niveau | Preuve | Portée |
|---|---|---|
| Copies identiques | même empreinte de contenu (SHA-256) : certain | documents analysés |
| Même document, formes différentes | textes très proches (similarité ≥ `--seuil`, 0,95 par défaut) : probable | documents analysés |
| Même nom et même taille | contenu non lu : indice à vérifier | photos, inventaire seul… |

Pour chaque groupe : la preuve, la place occupée en trop, et les fichiers (date, taille, chemin).
Le résumé final (sans aucun nom) est transmissible ; il figure aussi dans `penny diag`.
Le seuil de similarité est à ajuster sur vos données : trop bas, des documents seulement voisins
sont regroupés ; trop haut, des versions différentes du même document échappent.

#### Comprendre une réponse « pas trouvé » : `--expliquer`

```
$ penny-lancer ask "<question>" --expliquer
```
Affiche, **pour votre écran**, les extraits trouvés par la recherche, les personnes reconnues dans
chacun, et ceux écartés (document d'une autre personne pour une question en « mon / ma »). La
dernière ligne, « Résumé transmissible », ne contient que des nombres : extraits trouvés, écartés,
donnés au modèle, cités, réponse donnée ou non. C'est elle qu'on peut transmettre à Claude.

Quand Penny ne conclut pas alors que des documents semblent liés, elle les liste quand même
(« Documents qui en parlent peut-être »). Quand tous les documents trouvés concernent d'autres
personnes, elle le dit au lieu de donner leur information comme la vôtre.

### 11.5 ter Qui est « moi » : `penny moi`

**Constaté le 07/12** : à « date d'expiration de ma carte d'identité », Penny a trouvé les cartes de
plusieurs membres de la famille et donné une date sans dire à qui elle appartenait. Elle ne savait
pas qui est « moi ».

```
$ penny-lancer moi
```
Penny liste les personnes les plus citées dans vos documents (une fois par document ; les organismes
sont écartés) et propose la première ; **vous confirmez** (Entrée), choisissez un autre numéro, ou
tapez votre nom. Un proche peut être plus cité que vous : c'est pour cela qu'elle demande. Elle
propose ensuite les autres noms un par un : indiquez le lien (conjoint, fils…) ou Entrée si ce n'est
pas un proche ; « v » montre les documents qui citent un nom inconnu. Les noms restent sous le compte `penny` (base + `penny-data/decisions/personnes.md`) ;
`penny diag` n'en contient aucun.

Autres usages :
```
$ penny-lancer moi --liste
$ penny-lancer moi --proche "Prénom Nom" --lien fille
$ penny-lancer moi --alias "Prénom Nom-de-naissance"
$ penny-lancer moi --oublier "Prénom Nom"
```

Effet sur les réponses (règles de Penny, pas jugement du modèle) :
- un document est rattaché à une personne quand son **prénom et son nom** figurent dans la fiche ou
  le texte (« Marie Dupont » ne se confond pas avec « Jean Dupont ») ;
- question en « ma / mon / mes / je » : les documents des **autres** personnes déclarées sont écartés
  (et la réponse le dit) ; un document sans personne reconnue reste, signalé « titulaire non
  identifié » ;
- sources concernant plusieurs personnes : la réponse les nomme, source par source ;
- tant que vous n'êtes pas déclaré, une question en « ma / mon » le rappelle.

Testé sur une famille inventée (trois cartes d'identité). À vérifier sur vos documents : un nom mal
lu par l'OCR ou écrit autrement (nom de naissance) ne sera pas reconnu → `--alias`.

### 11.5 quinquies Dire à Penny ce qu'aucun document ne dit clairement : `penny retenir`

**Constaté le 07/12** : à « Quel est mon club de basket ? », Penny a cité une source et donné un
club faux : aucun document ne dit clairement lequel est le vôtre (feuilles de match, convocations…).

```
$ penny-lancer retenir "Mon club de basket est …"
$ penny-lancer retenir --liste           # en vigueur et historique
$ penny-lancer retenir --oublier 3       # effacé pour de bon (versions antérieures comprises)
```
Dans `penny-go`, à l'étape des questions : `! Mon club de basket est …`.

- Le fait est gardé tel que vous l'avez dit, daté, sous le compte `penny` (base +
  `penny-data/decisions/faits.md`). `penny diag` ne donne que leur nombre.
- À chaque question, les faits liés (sens proche ou mots en commun) sont donnés au modèle **avant**
  les extraits, comme **prioritaires** ; la réponse les cite `[F1]` et les rappelle sous « Ce que
  vous avez déclaré ». Si un document les contredit, la réponse doit le signaler.
- Un nouveau fait sur le même sujet : Penny demande s'il remplace l'ancien ; l'ancien est gardé
  dans l'historique avec sa date, mais n'est plus utilisé.
- Valable pour toute information stable : employeur, assureur, médecin traitant, club…

Seuils de rapprochement (fait lié à la question, même sujet) : **supposés**, à ajuster à l'usage.

### 11.5 sexies Échéances : `penny echeances`

Schéma validé le 10/12/2026. Rien à lancer à part : chaque `penny scan` (donc `penny-go` et la
mise à jour de nuit) examine les documents analysés qui ne l'ont pas encore été.
```
$ penny-lancer echeances                 # 6 prochains mois, puis celles déjà passées (12 mois)
$ penny-lancer echeances --mois 12
$ penny-lancer echeances --citations     # avec la phrase exacte du document
$ penny-lancer echeances --fausse 12     # erreur : ne plus la montrer
$ penny-lancer echeances --reglee 12     # c'est fait (rythme : fait aujourd'hui)
$ penny-lancer echeances --chercher      # examiner tout de suite tous les dossiers
```
- **Repérage ciblé** : seuls les passages autour de mots d'échéance (« expire », « valable
  jusqu'au », « renouvellement », « garantie », « contrôle technique », « avant le »…) contenant une
  date sont envoyés au modèle local ; un document sans ces mots ne lui est pas envoyé du tout.
- **Vérification par règle** : la phrase citée par le modèle doit figurer dans le document et
  contenir la date ; sinon l'échéance est écartée (pas de date inventée).
- **Personne** : rattachée par la règle des personnes déclarées (`penny moi`), sinon « titulaire non
  identifié ».
- **Rythmes** : `penny-lancer retenir "Coiffeur toutes les 5 semaines, dernière fois le 2 décembre 2026"`
  → échéance récurrente ; `--reglee fait:N` la repousse à partir d'aujourd'hui.
- **Corrections** gardées à part : elles tiennent même si le document est réexaminé.
- Le résumé de nuit et `penny-go` donnent le nombre d'échéances dans les 60 jours ; pas encore de
  notification (décision du 07/12).

Premier passage : tous les documents déjà analysés sont examinés une fois (un appel au modèle par
document qui contient des mots d'échéance ; durée à mesurer). Testé sur une famille inventée.

### 11.5 quater Mise à jour automatique chaque nuit : `penny-auto`

```
$ penny-auto activer             # chaque nuit à 3 h 17 ; --heure 1 pour 1 h 17
$ penny-auto autoriser           # une fois : macOS autorise l'appli de la tâche de nuit à lire OneDrive
$ penny-auto lancer              # un passage tout de suite (le même que la nuit) : à faire une fois pour essayer
$ penny-auto statut              # activée ? dernier résultat
$ penny-auto journal             # fin du journal
$ penny-auto desactiver          # retire la tâche et la règle sudo
```
Un passage : tous les dossiers ouverts à Penny, **nouveaux documents et documents modifiés
seulement**, PDF scannés compris, images de côté. **Rien n'est décidé à votre place** : les dossiers
« à décider » le restent et sont comptés dans le résumé. Notification macOS à la fin (nombres
seuls) ; `penny-go` affiche le dernier résultat au démarrage et propose l'activation.

Ce que `activer` installe (votre mot de passe administrateur, une fois) :
- **une règle sudo limitée**, `/etc/sudoers.d/penny-auto` (vérifiée par `visudo`, `root:wheel 0440`) :
  votre compte peut lancer **sans mot de passe**, sous `penny`, **uniquement** `penny scan …`,
  `penny etat …` et `penny --version`. Ces commandes n'affichent aucun contenu (au plus des noms
  de fichiers avec `--details`). `ask`, `docs`, `moi`… demandent toujours le mot de passe.
  **Compromis** : un programme malveillant sous votre compte pourrait lancer une analyse ou lire
  des compteurs sans mot de passe, pas lire la mémoire de Penny ;
- **une tâche de nuit** dans votre session, `~/Library/LaunchAgents/local.penny.actualisation.plist`
  (votre session parce que OneDrive ne rend ses dossiers lisibles qu'à vous, vérifié le 19/11).
  Mac endormi à l'heure prévue : le passage a lieu au réveil. Capot fermé sur batterie : il attend.
  Journal : `~/Library/Logs/penny/actualisation.log`.

**Constaté le 08/12** : la première nuit a tourné (03 h 32, au réveil du Mac) mais a répondu « aucun
dossier ouvert » : macOS (protection TCC) refuse l'accès aux dossiers OneDrive à un script lancé par
launchd. L'accès s'accorde **par appli**. Corrections :
- la tâche de nuit lance une petite appli, `~/Applications/Penny Actualisation.app`, créée par
  `osacompile` (intégré à macOS), jamais refaite ensuite (une appli refaite perdrait l'accès) ;
- `penny-auto autoriser` la lance une fois devant vous : à la question « … souhaite accéder aux
  fichiers gérés par OneDrive », **Autoriser**. Sans question, ou si l'accès reste refusé : Réglages
  Système → Confidentialité et sécurité → **Accès complet au disque** → « + » → l'appli → activer,
  puis relancer `penny-auto autoriser` ;
- la liste des dossiers vient de la base de Penny (`penny etat --liste`), plus d'un parcours de
  OneDrive ; un refus de macOS est dit clairement dans le résumé (« refusé par macOS »).

Appli lancée par `open` depuis launchd et accès accordé par appli : **supposé** d'après des retours
d'utilisateurs (pas de documentation Apple précise) ; à confirmer par `penny-auto statut` le
lendemain de `penny-auto autoriser`.

### 11.6 Critère de réussite de l'incrément 1

| Test | Attendu |
|---|---|
| Inventaire | même nombre de fichiers que OneDrive pour ce dossier ; chacun a un statut |
| 10 questions | au moins 8 bonnes avec la bonne source ; aucune source inventée |
| 2 questions sans réponse | « Je n'ai pas trouvé… » et rappel du périmètre |
| Relance de `penny scan` | `0 analysés` : rien n'est refait |
| Interruption (`Ctrl-C`) puis relance | reprise sans tout refaire |
| `penny diag` | aucun nom de fichier ni contenu |
| Temps | relevés par `penny diag` (non bloquant) |

Bilan à noter : score sur 10, temps moyen par document et par question, limites constatées.

---

## Pièges rencontrés

| Symptôme | Cause | Solution |
|---|---|---|
| `sudo -iu penny` refuse votre mot de passe | `sudo` attend **votre** mot de passe et exige un compte administrateur | Utiliser `su - penny` (mot de passe de `penny`) |
| `orb start` : `missing TCC permission` | Autorisation macOS jamais accordée à `penny` | Étape 6 |
| `permission denied … unix:///var/run/docker.sock` | `penny` tente d'utiliser **votre** Docker (refus = isolation correcte) | `docker context use orbstack` après l'étape 6 |
| Un second `su - penny` se lance tout seul | Plusieurs lignes collées d'un coup après un `su` | Coller ligne par ligne ; `exit` jusqu'à retrouver votre invite |
| `zsh: you have running jobs` | Ollama lancé en tâche de fond | `disown` puis `exit` |
| Écran « Docker / Kubernetes / Linux » | Premier lancement d'OrbStack | Choisir Docker |
| `vmgr … missing TCC permission for data storage directory` au démarrage | OrbStack lancé par launchd (testé le 08/11) | Pas de démarrage automatique de Docker sur le Mac : `su - penny -c 'orb start'` |
| Étape 9 : `~/penny` introuvable sous `penny` | Ancienne version du tutoriel (copie du dépôt jamais créée) | Penny est déployée dans `/opt/penny` (étape 11.2), puis vérification par `/opt/penny/current/scripts/install.sh` |
| `penny scan` : « ne peut pas lire ce dossier » | Nom différent, chemin pris depuis la mauvaise racine, ou droits manquants (niveau intermédiaire sans `search`, dossier sans lecture) | `penny-acces ajouter "<dossier>"` depuis votre compte ; `penny onedrive check "<dossier>"` indique le niveau en cause |
| Refus « Penny doit tourner sous le compte penny » alors qu'on est sous `su - penny` | Le garde-fou lisait `USER`/`LOGNAME` (corrigé le 18/11 : compte réel du processus) | Redéployer |
| `penny: error: unrecognized arguments` sur une commande documentée | Ancienne version encore déployée | Comparer `penny --version` et `git log --oneline -1`, puis `git pull` et redéployer |
| `sqlite3.OperationalError: database is locked` sur `penny status` pendant un scan | Les consultations écrivaient dans la base (corrigé le 18/11) | Redéployer ; les consultations sont désormais en lecture seule |
| `Ollama injoignable … (HTTPError)` | Ollama répondait par une erreur, mal présentée (corrigé le 18/11) | Redéployer, puis `penny models check` donne la raison |
| Inventaire « 0 fichiers … 5978 disparus » | Dossier devenu illisible pour penny, pris pour un dossier vide (défaut corrigé le 18/11) | Redéployer : l'inventaire refuse désormais de conclure et indique l'erreur ; les fichiers marqués à tort sont retrouvés avec leurs analyses au prochain inventaire réussi. Vérifier l'accès avec `penny onedrive check "<dossier>"` |
| `Penny ne peut pas lister ce dossier` avec errno 1 / « Operation not permitted », alors que le diagnostic montre des droits corrects | Protection de la vie privée de macOS (TCC) sur les dossiers OneDrive, attribuée à l'application de terminal | Étape 11.3, point 4 : autoriser l'application de terminal |
| Accès perdu par intermittence (« BLOQUÉ … TCC », errno 1), qui revient seul | OneDrive décharge la liste des dossiers ; seul votre compte peut la recharger (vérifié le 19/11) | Lancer depuis votre compte avec `penny-lancer …` |
| Un bloc de commandes collé derrière `sudo` n'affiche rien | La saisie du mot de passe avale les lignes suivantes | Une commande à la fois |

## Constats de sécurité (testés)

| Test | Résultat |
|---|---|
| `penny` utilise le Docker du développeur | Refusé |
| Docker de `penny` isolé dans `/Users/penny/.orbstack` | Oui |
| Ollama de `penny` écoute sur le réseau | Non, 127.0.0.1 uniquement (aussi lancé par launchd) |
| Ollama de `penny` démarre seul après redémarrage | Oui (LaunchDaemon, 08/11) |
| Docker de `penny` (OrbStack) démarre par launchd | **Non** : refus TCC au démarrage à froid |
| Lecture croisée des dossiers personnels | Refusée dans les deux sens |
| Ollama de `penny` joignable depuis votre compte | **Oui** : 127.0.0.1 n'isole pas les comptes d'un même Mac → la base et le serveur MCP de Penny exigeront une authentification même en local |

## Limites du prototype

- Après un redémarrage, FileVault bloque tout jusqu'à la saisie d'un mot de passe ; Ollama
  démarre ensuite seul, **Docker non** : `su - penny -c 'orb start'` (étape 7).
- Mac en veille = Penny à l'arrêt (rappels de secours via ntfy sur le VPS).
- OrbStack sans interface graphique ne se met pas à jour seul : mise à jour volontaire avec
  `brew upgrade --greedy orbstack`, ce qui convient aux versions figées.

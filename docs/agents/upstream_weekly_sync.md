# Synchronisation hebdomadaire de `custom` avec upstream

Procédure exécutée chaque semaine par la tâche planifiée « Synchro Floppy upstream » (app Claude, dossier `/home/nicolas/Dev/Floppy-Fork`). Nicolas a autorisé ce job à pousser `custom` et `latest` sur `origin` et à déployer sur Unraid sans validation, seulement si toutes les vérifications passent.

Upstream publie une version `v*` chaque vendredi vers 3 h. La cible est la dernière de ces étiquettes, pas la pointe de `upstream/latest`.

## Étapes

1. **Cible.** `git fetch upstream --tags --prune` et `git fetch origin --prune`. Cible : `gh release list -R dannyvfilms/Floppy -L 1 --json tagName --jq '.[0].tagName'`. Si `git merge-base --is-ancestor <tag> origin/custom` réussit, il n'y a rien à faire : rapport « rien de neuf », fin.
2. **Worktree.** `git worktree add -b chore/sync-custom-<tag> .worktrees/sync-custom-<tag> origin/custom`. Ne jamais travailler dans le checkout principal, qui contient souvent du travail non commité de Nicolas. Le `uv` système est plus récent que le `required-version` de `pyproject.toml` : installer cette version depuis `~` (`uv venv --allow-existing ~/.cache/floppy-uv-<version>` puis `uv pip install --python ~/.cache/floppy-uv-<version>/bin/python uv==<version>`) et mettre `~/.cache/floppy-uv-<version>/bin` en tête du `PATH` pour toutes les commandes suivantes, `scripts/test.sh` compris. Dépendances : `uv sync --locked`, puis `npm ci` et `npm --prefix expo ci --ignore-scripts` (des tests de rendu chargent les modules Expo).
3. **Fusion.** `git merge --no-ff --no-commit <tag>`. Pour chaque conflit, garder le comportement des deux côtés : les correctifs upstream arrivent, les fonctions de la fork survivent, adaptées aux nouvelles API d'upstream. `AGENTS.md` : garder la version de la fork. Une fonction de la fork qu'upstream a migrée en React doit être portée dans le composant React, pas abandonnée.
4. **Migrations.** La fork garde son propre graphe. Une nouvelle migration upstream dont la dépendance n'existe pas dans la fork est rebranchée sur la dernière migration de la fork pour la même app (même intention, nom de fichier upstream conservé pour que les synchros suivantes s'enchaînent). Plusieurs feuilles dans une app : migration de fusion `makemigrations --merge`. Ne jamais réécrire une migration déjà appliquée en production.
5. **Fichiers générés.** `npx @tailwindcss/cli -i ./src/static/css/input.css -o ./src/static/css/main.css` puis `npm run build:ui`. Depuis `v26.12.24`, `src/static/ui/` est ignoré par Git et construit par le `Dockerfile` : en cas de conflit sur ces fichiers, `git rm -r --cached src/static/ui` puis reconstruire.
6. **Portes (toutes vertes, sinon pas de publication).**
   - `uv run --no-sync ruff check src`
   - `scripts/audit_dependencies.sh` (failles connues des dépendances)
   - `SECRET=test-only uv run --no-sync python src/manage.py makemigrations --check --dry-run`
   - migration complète sur une base SQLite vide (`FLOPPY_DATA_DIR=<dossier temporaire du scratchpad>`)
   - `SECRET=test-only scripts/test.sh --shards 8` (suite rapide complète, environ 8 min ; en série elle dépasse son délai)
   - `npm run check:ui`, `npm run check:ui-architecture`, `npm run test:js-logic`, `npm run test:ui-render`
   `check:ui-architecture` compare à `HEAD` : le juger après le commit de fusion, et vérifier avec `UI_ARCH_BASE=<tag>` que seuls des contrôles déjà présents dans la fork ressortent.
   Les workflows GitHub `Lint` et `Latest Health` sont désactivés sur la fork : leurs règles visent les PR et les migrations d'upstream. Ces portes locales les remplacent.
   Le préflight ne se juge que sur Unraid (étape 10) : en local, Redis et la base ne tournent pas.
   Un test rouge se corrige à la racine. Ne jamais affaiblir un test, le sauter, ni retirer une fonction de la fork pour passer.
7. **Commit.** Message `chore: sync custom with dannyvfilms/Floppy <tag>`, corrections éventuelles en commits séparés.
8. **Publication.** Worktree de déploiement : `git worktree add -f .worktrees/custom-deploy custom` s'il n'existe pas (le `-f` contourne d'anciens worktrees Windows enregistrés sur `custom`). Dedans : `git merge --ff-only origin/custom`, `git merge --ff-only chore/sync-custom-<tag>`, puis `pwsh ./publish.ps1 -NonInteractive -Confirm`. Le script pousse `custom`, attend l'image GitHub Actions « Custom Docker Image », sauvegarde la base, remplace le conteneur et revient en arrière seul si la santé échoue. Jamais de `--force`.
9. **Miroir `latest`.** `git push origin <tag>:refs/heads/latest`, seulement en avance rapide.
10. **Contrôle.** `ssh unraid-server "docker exec Floppy python /floppy/manage.py floppy_preflight"` et l'état `healthy` du conteneur `Floppy`.
11. **Nettoyage.** Supprimer le worktree et la branche `chore/sync-custom-<tag>` une fois `custom` publié.

## Échec

Une porte rouge non corrigible, une fonction de la fork impossible à garder, ou un échec de `publish.ps1` : ne rien pousser de plus, laisser le worktree et la branche pour reprise, et le dire dans le rapport (étape, cause, ce qui reste en production).

## Rapport

En français, court, sans action demandée si tout va bien :
- **Statut** : déployé `<tag>` (image `sha-<commit>`), rien de neuf, ou échec à l'étape N.
- **Ce qui s'est bien passé** : conflits résolus, migrations rebranchées, tests, santé Unraid.
- **Nouveautés** : 5 à 8 points tirés de `gh release view <tag> -R dannyvfilms/Floppy`, formulés pour un utilisateur.
- **Fonctions de la fork adaptées** : seulement si une a changé de forme.

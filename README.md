# 🍁 Maple Tracker — suivi de progression MapleStory GMS

Collecte automatique et quotidienne de la progression de personnages **MapleStory GMS (EU/NA)**,
stockage historisé en **SQLite**, analyse dans un **notebook Jupyter**, et restitution dans un
**tableau de bord web** (GitHub Pages) et un **classeur Excel**.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB) ![SQLite](https://img.shields.io/badge/SQLite-window%20functions-003B57) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-cron%20quotidien-2088FF)

---

## Ce qui est suivi

| Donnée | Source | Fréquence |
|---|---|---|
| Niveau, EXP dans le niveau, **EXP %**, EXP totale cumulée | Classement général Nexon | quotidienne |
| **EXP gagnée / jour** (calculée), projections de level-up | Calcul SQL + table d'EXP | quotidienne |
| Rang **global**, **monde**, **classe** (+ variation) | Classements Nexon | quotidienne |
| EXP gagnée dans la semaine / le mois (classement hebdo/mensuel) | Classements Nexon | quotidienne |
| **Légion** : niveau, raid power, rang | Classement Légion | quotidienne |
| Score de **succès** (achievement), palier, rang | Classement succès | quotidienne |
| **Renommée** (fame), rang | Classement renommée | quotidienne |
| Classe, monde, avatar | Classement général | quotidienne |
| **Culvert**, **Flag Race** | ✍️ saisie manuelle (aucune source publique) | hebdomadaire |

Soit **8 appels** par personnage et par jour, espacés de 0,6 s.

## Architecture

```mermaid
flowchart LR
    A[API publique<br/>classements Nexon GMS] -->|python -m tracker collect| B[(SQLite<br/>data/maplestory.db)]
    F[Formulaire GitHub<br/>ou CLI] -->|Culvert / Flag| B
    B -->|vues SQL v_progress, v_latest| C[python -m tracker export]
    C --> D[docs/data/dashboard.json<br/>→ site GitHub Pages]
    C --> E[data/export/*.xlsx · *.csv]
    B --> G[notebooks/analyse_progression.ipynb]
    H[GitHub Actions<br/>cron 19:37 UTC] -.->|tous les jours| A
```

```
maplestory-tracker/
├── config/characters.json       ← la liste des personnages suivis
├── tracker/                     ← package Python (collecte, base, exports)
│   ├── nexon.py                 client de l'API de classement
│   ├── collector.py             8 classements → 1 relevé/jour
│   ├── db.py                    schéma SQLite + vues d'analyse
│   ├── levels.py / exp_table.json   table d'EXP 1→300, % et projections
│   ├── export.py                JSON du dashboard, Excel, CSV
│   └── demo.py                  historique simulé (base séparée)
├── data/maplestory.db           ← la base (commitée par le bot)
├── data/export/                 ← maplestory_tracker.xlsx + CSV
├── docs/                        ← le site (GitHub Pages)
├── notebooks/analyse_progression.ipynb
├── tests/                       ← pytest + réponses API réelles en fixture
└── .github/workflows/           ← relevé quotidien, saisie hebdo, ajout de perso
```

## Démarrage rapide (en local)

```bash
pip install -r requirements.txt

python -m tracker update                        # relevé du jour + exports
python -m tracker weekly -c Saffronyx --culvert 61500 --flag 1000
python -m tracker add-character MonAutrePerso --region eu --label Mule
python -m tracker demo                          # données simulées pour tester

python -m http.server -d docs 8000              # → http://localhost:8000
python -m pytest -q                             # tests
```

## Mise en ligne sur GitHub (suivi automatique)

1. **Créer un dépôt public** (ex. `maplestory-tracker`) et y pousser ce dossier.
2. **Settings → Actions → General → Workflow permissions** : cocher *Read and write permissions*.
3. **Settings → Pages** : *Source = Deploy from a branch*, branche `main`, dossier **`/docs`**.
4. **Actions → Relevé quotidien → Run workflow** pour le premier relevé.
   Ensuite il tourne seul tous les jours à 19:37 UTC.
5. Le site est en ligne sur `https://<pseudo>.github.io/maplestory-tracker/`.

### Saisir le Culvert chaque semaine
**Actions → Saisie hebdomadaire → Run workflow** → nom, score Culvert, score Flag Race.
(Fonctionne aussi depuis l'appli mobile GitHub.) Sans date, la saisie va dans la semaine en cours.

### Ajouter un personnage
**Actions → Ajouter un personnage → Run workflow** : le nom est vérifié dans les classements,
ajouté à `config/characters.json`, et son premier relevé est pris immédiatement.
Ou à la main : ajouter une ligne dans `config/characters.json`.

## Base de données

| Table / vue | Grain | Contenu |
|---|---|---|
| `characters` | 1 / personnage | région, monde, classe, avatar, premier/dernier relevé |
| `snapshots` | 1 / personnage / jour | toutes les métriques collectées (clé : personnage + date) |
| `weekly_manual` | 1 / personnage / semaine | Culvert, Flag Race, note (semaine = lundi) |
| `v_progress` | 1 / personnage / jour | + `level_decimal`, `exp_gained`, `exp_per_day` (fonctions fenêtre `LAG`) |
| `v_latest` | 1 / personnage | dernier relevé |
| `v_level_ups` | 1 / personnage / niveau | date d'apparition de chaque niveau |

L'EXP totale (`total_exp`) = EXP cumulée pour atteindre le niveau + EXP dans le niveau :
c'est elle qui rend le calcul de l'EXP gagnée juste même à travers un level-up.

## Sources & limites

- **API** : `https://www.nexon.com/api/maplestory/ranking/v1/no-auth/{eu|na}/{overall|world|job|legion|achievement|fame}`
  — non documentée, sans clé, utilisée par la page officielle des classements (vérifiée le 04/12/2026).
  Elle peut changer sans préavis : le test `tests/test_core.py` et `data/last_run.json` (réponses brutes du dernier relevé) aident à diagnostiquer.
- Les classements Nexon sont mis à jour **une fois par jour** : un relevé quotidien suffit.
- Un personnage absent des classements (trop bas niveau, compte banni, nom changé) ne peut pas être suivi.
- **Table d'EXP** : whackybeanz.com (KMS) — la table GMS diffère de quelques dizaines d'EXP sur des milliers de milliards, négligeable.
- **Culvert / Flag Race / boss** : aucune source publique → saisie manuelle.

## Données de démo

`python -m tracker demo` crée `data/demo.db` et `docs/data/demo.json` : 120 jours **simulés**
(rythme réaliste, plus de jeu le week-end, jours de repos). Le dernier jour de Saffronyx correspond au vrai relevé ;
DemoBishop et DemoHero sont fictifs. Le site affiche un bandeau « Mode démo » et le notebook marque ses graphiques
« données simulées ». Les données réelles ne sont jamais mélangées à la démo.

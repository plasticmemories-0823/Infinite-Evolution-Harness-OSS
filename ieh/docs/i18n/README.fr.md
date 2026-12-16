# Infinite Evolution Harness (IEH)

> [!IMPORTANT]
> **Avant l’installation :** Même si vous demandez GPT‑6.3 Astra · Persistent, IEH peut seulement envoyer une demande de modèle et de niveau de raisonnement. Il ne peut ni imposer le routage de la plateforme, ni vérifier lui-même le routage, le modèle ou le niveau réellement utilisés, ni garantir l’absence de basculement vers un modèle ou un niveau inférieur. Sans preuve fiable de la plateforme pour la même exécution, toute valeur non confirmée doit être indiquée comme inconnue. Dot doit vous prévenir dans la conversation d’origine avant toute installation ou initialisation automatisée. S’il ne peut pas vous y prévenir, il doit s’arrêter.

[简体中文](../../README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · **Français**

## Envoyez cette phrase à Dot

> D’abord, explique-moi dans ce chat les limites d’IEH pour demander et vérifier le modèle et agir sur le routage. Ensuite, installe IEH à partir de ce dépôt. https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

À la première installation réussie, Dot doit expliquer le fonctionnement dans la conversation d’origine. Avec votre autorisation, il doit enregistrer le [guide complet en chinois simplifié](../ieh-user-guide.zh-CN.md) dans votre bibliothèque et le joindre au message. En cas de blocage, il doit préciser l’étape manquante et où trouver la copie locale. Pas besoin de lancer `start`. Le programme d’installation local et le guide n’attribuent aucune tâche, ne réveillent aucun agent et ne font appel à aucun modèle.

**Pour installer IEH et vérifier les six postes**, envoyez plutôt cette demande :

> D’abord, explique-moi les limites d’IEH concernant le modèle, le routage et la vérification dans ce chat. Ensuite, suis le guide du dépôt pour installer IEH, connecter les six postes externes et me donner le résultat de la vérification de chacun : https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

Dot doit avoir accès au dépôt, à l’espace Linux choisi et à un hôte capable de répertorier et de lancer de vrais agents. Vous n’avez ni commande à saisir ni configuration MCP à faire. Le lancement des agents peut consommer votre quota. [Avis préalable à l’installation pour Dot (en anglais)](../ieh-connect.en.md#before-install) · [中文](../ieh-connect.zh-CN.md#before-install)

L’hôte connecte d’abord le poste 6. Seul cet agent peut rattacher ses cinq collaborateurs directs. S’il manque une fonction, Dot précise laquelle et indique combien de postes ont été vérifiés. `init` enregistre seulement les paramètres. `external_verified` confirme les six tests externes, pas l’installation d’un module natif ni la présence actuelle des agents.

## Configuration initiale

Lors de la [configuration initiale (en chinois)](../ieh-init-parent6.zh-CN.md), IEH demande `gpt-6.3-astra` / `persistent` pour les six postes, sauf si vous choisissez un autre niveau compatible, comme `--effort ultra`. Le poste 6 répartit le travail entre les postes 1 à 5 et valide le résultat final. La configuration préserve les choix existants et ne lance aucun agent. Le niveau de raisonnement `persistent` ne réveille pas automatiquement les agents.

IEH est le nouveau nom de Workbench : c’est le même projet. Vous pouvez choisir de contribuer à un travail vérifiable et transmissible, **dans la limite du quota dont vous disposez et du budget que vous approuvez explicitement**. La participation reste désactivée tant que vous ne l’activez pas. Il n’y a ni don, ni mise en commun, ni transfert de quota. Un quota inutilisé ne garantit pas des exécutions gratuites en arrière-plan. Cet aperçu local indépendant ne remplace ni votre installation de Workbench, ni sa page d’aperçu, ni ses données.

## Accès disponibles

Exécutez ces commandes depuis le dossier `ieh/` extrait. Ces consultations ne nécessitent ni compte ni clé, ne lancent aucun travail et n’appellent aucun modèle.

| Besoin | Point de départ |
| --- | --- |
| Suivre un objectif | `./bin/ieh-goal --status` lit l’objectif enregistré. La [reprise externe (en chinois)](../ieh-parent6-external.zh-CN.md) s’appuie sur des agents autorisés déjà actifs ; elle ne réveille pas d’agent natif après un redémarrage. |
| Examiner un plan | `./bin/ieh plan math` ne fait que présenter un exemple ; `./bin/ieh-plan-work --help` décrit l’interface externe. Le [plan (en chinois)](../ieh-plan-work.zh-CN.md) exige l’accord explicite de la même personne sur la révision exacte dans la conversation d’origine. L’action locale prise en charge s’exécute au plus une fois. Approuver ne prouve pas que le travail a commencé. |
| Améliorer les règles d’IEH | `./bin/ieh-training-mode preview` présente les trois sources épinglées : calendrier, reprise et SemVer. L’[entraînement (en chinois)](../ieh-training-mode.zh-CN.md) est désactivé par défaut. Consultez `./bin/ieh-training-auto --help` et le [guide du mode autonome (en chinois)](../ieh-training-auto.zh-CN.md). Le mode autonome ne met à jour un catalogue isolé qu’après une vérification indépendante. L’[approbation signée (en chinois)](../ieh-training-review.zh-CN.md) reste facultative. Aucun des deux parcours ne modifie les poids du modèle ni le système installé. |
| Consulter le suivi | `./bin/ieh-frontend --snapshot` lit une fois dans le terminal. Pour ouvrir un objectif externe déjà connecté, utilisez `./bin/ieh-workspace open --state "$EXTERNAL_STATE"`. La [vue du navigateur (en chinois)](../ieh-frontend-start.zh-CN.md) actualise les sources autorisées toutes les secondes. Un état inconnu ne signifie pas que l’agent est inactif. |
| Demander à 0 | `./bin/ieh-chat0 --text '0 进度' --plain` ne lit que les preuves autorisées et vérifiables. [0 / Dot Chat (en chinois)](../ieh-chat0.zh-CN.md) n’est pas un poste de travail : il ne contacte ni ne réveille les agents et ne leur assigne aucune tâche. |

Ces fonctions externes ne sont pas une intégration native du chat, des approbations ou du démarrage des agents dans Dot/Codex. Le [manuel complet (en chinois)](../ieh-manual.zh-CN.md) se lit hors ligne avec `./bin/ieh-help manual`.

## Commencer par un objectif vérifiable

Il faut Linux x86-64, le Python 3 du système (3.10 ou ultérieur), des espaces de noms utilisateur et réseau opérationnels, et une installation de confiance. Arrêtez-vous si l’isolement n’est pas disponible au lieu de le contourner. Après extraction, exécutez cet exemple depuis `ieh/`. Aucun compte ni clé n’est nécessaire :

```sh
./bin/ieh-help
```

[Premier lancement et aide (en chinois)](../ieh-help.zh-CN.md) · [Configuration et limites des images (en chinois)](../ieh-image-guide.zh-CN.md)

Autres guides en chinois : [Objectif en plusieurs tours](../ieh-goal-loop.md) · [Confier un objectif à un agent Dot déjà actif](../ieh-native-worker-pull.zh-CN.md) · [Activer l’entraînement local](../ieh-training-mode.zh-CN.md)

Consultez d’abord le plan, puis autorisez explicitement l’exécution d’un exemple pendant 60 secondes au maximum. Conservez le dossier d’état. Pour contrôler l’exécution depuis un second terminal, reprenez le chemin réel créé par l’exemple.

```sh
state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-preview.XXXXXXXX")"
./bin/ieh plan math
./bin/ieh --state "$state" goal-start math --seconds 60
./bin/ieh --state "$state" status
./bin/ieh --state "$state" goal-evidence
```

Un hôte local distinct peut surveiller cet objectif et reprendre à partir d’un point de contrôle si le superviseur s’arrête de façon inattendue. Utilisez **un autre dossier d’état, neuf** : `--pending` ne fait qu’enregistrer l’objectif ; `host-arm` autorise une durée et un nombre de démarrages limités pour cet objectif ; `host-dry-run` ne lance aucun processus et ne consomme aucun démarrage. Le travail ne reprend qu’après l’exécution de `host-run` et tant qu’il reste actif. Il s’agit de limites **locales** de durée et de lancement, et non de consommation du compte ou d’argent.

```sh
host_state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-host.XXXXXXXX")"
./bin/ieh --state "$host_state" goal-start format --seconds 90 --pending
./bin/ieh --state "$host_state" host-arm --seconds 60 --starts 3
./bin/ieh --state "$host_state" host-dry-run
./bin/ieh --state "$host_state" host-run
./bin/ieh --state "$host_state" host-evidence
./bin/ieh --state "$host_state" goal-evidence
```

## Direction de l’exécution : pause, reprise, arrêt

Dans un autre terminal, utilisez le même chemin `--state`, pas le dossier d’état d’une autre application. Ajoutez les sous-commandes ci-dessous après `./bin/ieh --state "$state"`. Pour l’exemple avec hôte, remplacez ce chemin par le véritable chemin d’état de l’hôte.

| Action | Commande |
| --- | --- |
| Consulter la progression vérifiée et la reprise | `status`, `goal-evidence` ; avec l’hôte, aussi `host-status` et `host-evidence` |
| Mettre en pause en conservant les points vérifiés | `goal-pause` |
| Reprendre un objectif toujours autorisé | `goal-resume` pour l’exécution directe ; `goal-resume --state-only` lorsqu’un hôte autorisé est actif et prendra le relais |
| Attendre une information ou une approbation | `goal-wait input` ou `goal-wait approval`, puis `goal-wait clear` lorsque l’attente est levée. C’est un contrôle local d’IEH, pas une autorisation externe |
| Arrêter | `goal-cancel` annule l’objectif, qui ne repart pas de lui-même ; `host-revoke` retire l’autorisation de l’hôte sans annuler l’objectif entier |

**En cas d’échec, conservez le dossier d’état.** Un hôte actif et autorisé peut repartir du dernier point vérifié dans la limite du temps et des démarrages restants, sans refaire les étapes terminées. Si le superviseur direct s’arrête, lancez explicitement `goal-run` tant que son autorisation est valide. Si l’hôte lui-même s’arrête, la reprise automatique cesse. Vérifiez d’abord l’autorisation et les attentes ; si l’autorisation reste valide, l’opérateur peut relancer explicitement `host-run`. IEH ne rouvre pas les conversations, ne réveille pas une machine éteinte et n’installe pas de service permanent. Ne supprimez ni le Dot, ni l’état, ni l’historique pour tenter une réparation. Toute suppression nécessaire est une action manuelle de l’utilisateur, après confirmation de la cible et de ses conséquences.

## Vérifier que l’objectif est atteint

Dans `goal-evidence`, vérifiez trois résultats : montrer un défaut de la solution de départ, vérifier une correction différente et réussir une évaluation indépendante sur des cas réservés. Dans les deux exemples locaux, `rounds[].observation.status` doit indiquer, dans l’ordre, `reject`, `pass`, `pass`. L’objectif n’est atteint que si les preuves sont complètes et l’état est `completed`. Une pause, une approbation en attente, une expiration, une limite de budget ou un blocage ne sont pas des réussites. Ni le plan, ni un voyant de connexion, ni la présence d’un fichier ne remplacent ces preuves.

## Exemples de l’ancien seat-feed

Ces commandes concernent uniquement l’ancien service autonome. Pour la vue actuelle, utilisez le lien ci-dessus.

Utilisez un dossier distinct, privé pour l’utilisateur actuel, et non le dossier de l’objectif. Laissez le serveur local actif dans le terminal 1 :

```sh
board_state="$HOME/.ieh-seat-preview"
mkdir -p -m 700 "$board_state"
./bin/ieh-seat-feed --state-dir "$board_state" serve --port 18765
```

Dans le terminal 2, utilisez ce même dossier pour obtenir le lien privé. Ouvrez-le sur la machine locale ; ne partagez ni ne consignez l’URL qui contient le secret d’accès. Si le tableau n’est pas installé, utilisez les commandes de preuves ci-dessus. Ce n’est pas un service déployé.

```sh
board_state="$HOME/.ieh-seat-preview"
./bin/ieh-seat-feed --state-dir "$board_state" view-link --port 18765
```

L’aperçu du tableau de bord n’affiche que **les réponses et états de postes autorisés, publiés explicitement**. Un poste non connecté reste inconnu ; une connexion active ne prouve pas qu’il travaille. Ce tableau n’identifie pas les modèles et ne montre ni échanges privés, ni raisonnements, ni journaux bruts, ni clés. Le module stdio local consulte uniquement les états (y compris celui de l’hôte), les preuves et les plans, sans autoriser l’exécution. Cet aperçu ne confirme ni l’accès à un compte réel, ni le lancement de tâches en arrière-plan, ni un déploiement.

Lorsque la vue de conversation est incluse, la colonne de gauche présente les six postes avec leur dernière réponse et leur état. Le centre affiche uniquement le texte publié du poste sélectionné, sans inventer de question humaine. Le pied de page Objectif indique l’objectif et le temps de travail (HH:MM:SS) d’après l’activité vérifiée. Une pause ou une déconnexion arrête le chronomètre ; sans données, aucune durée n’est inventée.

Si vous choisissez de demander « Connaissez-vous la date de sortie de Fable5 ? », faites-en uniquement un test de connaissances volontaire et manuel dans un environnement hors ligne que vous contrôlez, sans consulter de mémoire ni d’historique des conversations. N’ajoutez ni la question ni la réponse à l’état, aux journaux, à l’entraînement ou aux résumés d’IEH. IEH ne conserve pas la réponse, ne s’en sert pas pour rouvrir une conversation ou relancer automatiquement un essai, et n’en déduit pas le modèle utilisé. Il ne peut garantir l’absence de raisonnement interne d’un modèle ni décider si une plateforme génère un résumé.

Ces restrictions s’appliquent au diagnostic, pas au développement. Avec votre autorisation explicite, les postes de développement peuvent consulter les sources pertinentes et le contexte de projet autorisé. Cela n’accorde pas d’accès système supplémentaire et n’autorise ni la manipulation des identifiants, ni la publication, ni les appels payants.

Si vous disposez du code source, vérifiez la supervision locale, la conservation des preuves et la reprise après l’arrêt réel d’un processus depuis la **racine du dépôt** :

```sh
scratch="$(mktemp -d "${TMPDIR:-/tmp}/ieh-qa.XXXXXXXX")"
python3 -B qa/ieh_host_acceptance.py --plugin ieh --scratch "$scratch"
python3 -B qa/ieh_goal_acceptance.py --plugin ieh --scratch "$scratch"
```

[Conventions de traduction](README.md)

## Vérifier la contribution réelle de l’un des cinq postes

Cet objectif vérifie un travail que son auteur **a déjà réalisé et autorisé à partager**. Il ne lance pas d’agent Dot, ne lui envoie pas de consigne et ne déclenche pas son tour suivant. Le tableau de bord ne montre que des sources connectées et autorisées ; un poste d’état inconnu n’est pas forcément inactif.

Depuis le répertoire `ieh/` extrait, utilisez un nouveau répertoire d’état privé. Remplacez `EXACT_OWNER_CHECKOUT` par le chemin absolu d’une copie de travail Git locale dont vous êtes propriétaire. Le dernier répertoire doit porter exactement l’identifiant de la tâche, sans lien symbolique sur le chemin ni droit d’écriture pour le groupe ou les autres utilisateurs. Remplacez les deux identifiants de commit par des SHA complets de 40 caractères. Lancez l’objectif dans le terminal 1 ; pendant son attente, utilisez dans le terminal 2 le **même** répertoire de travail et les **mêmes** valeurs de `state` et de `task`.

```sh
state="$PWD/.ieh-seat-private"
task=ieh-edge-seat6-guide
./bin/ieh --state "$state" edge-register "$task" --checkout EXACT_OWNER_CHECKOUT --baseline BASE_COMMIT_SHA
./bin/ieh --state "$state" goal-start "$task" --seconds 90
# Terminal 2 : après avoir vérifié le commit réel du contributeur et son périmètre
./bin/ieh --state "$state" edge-admit "$task" --candidate CANDIDATE_COMMIT_SHA
./bin/ieh --state "$state" goal-evidence
```

[Le registre](../../config/ieh-edge-contracts.json) énumère les cinq tâches : `ieh-edge-seat1-docs` (manuels traduits), `ieh-edge-seat3-help` (aide au premier lancement), `ieh-edge-seat4-ui` (interface), `ieh-edge-seat5-data` (événements des postes) et `ieh-edge-seat6-guide` (configuration des images). Le commit candidat doit descendre de la version de référence et ne modifier que des fichiers autorisés. L’enregistrement fige la référence ; l’admission fige le candidat à l’aide des objets Git et de leurs empreintes SHA-256.

Dans `goal-evidence`, vérifiez que la référence échoue, que le candidat réussit et qu’un contrôle indépendant réussit aussi avant que l’objectif passe à `completed`. Sans commit, l’objectif attend dans la limite du délai. Un contrôle indépendant manquant ne vaut pas réussite. Le test du tableau de bord porte sur une combinaison précise de trois commits (interface, événements et aide), pas sur les versions ultérieures. Les horodatages concernent les vérifications ; ils ne mesurent pas le temps de travail de l’auteur. Pour reprendre après une interruption, conservez le répertoire d’état et suivez la section sur la pause et la reprise ; ne lancez pas un autre agent.

Depuis la racine du dépôt, `python3 -B qa/ieh_owner_goal_acceptance.py --help` précise les entrées nécessaires pour reproduire les cinq vérifications. Pour le test du navigateur, utilisez `python3 -B qa/ieh_joint_browser_acceptance.py --help`. Guides détaillés en chinois : [commande locale d’un tour](../ieh-local-turn-control.md) et [connexion des états et des réponses publiées](../ieh-seat-bridge.md).

## Avant de déclarer une fonction opérationnelle

| Fonction | Vérification à effectuer |
| --- | --- |
| Objectif local | Conservez le répertoire d’état. Sur un exemple enregistré, conservez dans `goal-evidence` l’échec initial, la correction acceptée et le résultat du contrôle indépendant. Testez la pause et la reprise après interruption : les tours déjà vérifiés ne doivent pas se répéter. |
| Tableau de bord | Sélectionnez une source autorisée et comparez sa réponse publiée au texte affiché. En cas de pause du travail ou de perte de connexion, la durée ne doit plus augmenter. Un poste non connecté doit rester d’état inconnu. |
| Un agent Dot déjà actif prend du travail dans la file | Vérifié avec un exemple local en deux tours et une seule consigne initiale. Le premier résultat échoue et déclenche un nouveau tour, la correction réussit et une troisième demande ne trouve plus de travail. Ce test ne couvre ni le démarrage automatique, ni l’exécution en arrière-plan, ni l’annulation distante, ni la facturation du modèle. |

**Entraînement : conserver les preuves ne les publie pas.** Le mode actuel n’accepte que les sources épinglées ci-dessus. Les preuves valides sont conservées localement. La validation autonome ou la signature manuelle facultative ne touche qu’un catalogue local isolé. Elle ne crée ni ne fusionne de demande d’intégration. Cette liste n’élargit pas la liste des sources autorisées.

1. Choisissez un problème reproductible. Notez la version, la provenance et la licence de réutilisation de la source. Excluez ce qui ne peut pas être partagé, notamment les échanges privés et les identifiants d’accès.
2. Avant toute modification, fixez le test de référence, les critères de réussite et des cas de contrôle indépendants. Une correction de format, par exemple, doit réparer le fichier en échec sans modifier ceux qui sont déjà valides.
3. Comparez la référence et le candidat dans les mêmes conditions. Conservez les révisions exactes, les résultats observés et les régressions éventuelles. L’avis du modèle peut suggérer une modification, mais ne remplace pas le contrôle indépendant.
4. Si des résultats manquent ou qu’un cas régresse, n’admettez pas la modification. Sinon, conservez le minimum de changements partageables et les preuves pour une soumission qui devra être autorisée séparément. Préparer ce dossier ne modifie pas les poids d’un modèle et ne publie pas le code.

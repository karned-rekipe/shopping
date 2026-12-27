# Simulation de portabilité

La stratégie interne de foyer vide accepte un sous-ensemble déjà importé si
tous les objets présents sont identiques au fichier validé. Tout objet
supplémentaire ou différent interrompt l'application avant écriture. Le flux
est entièrement contrôlé avant les modifications. Cette reprise n'est pas une
transaction inter-domaines et la stratégie reste désactivée par l'orchestrateur
tant que le parcours complet n'est pas prêt.

Le rapport de simulation comprend `planned.create`, `planned.update` et `planned.unchanged` : les deux premiers sont des changements possibles en cas de fusion. `target_state_sha256` représente l'état cible lu lors de l'analyse et permet à l'orchestrateur de détecter un changement avant application. La simulation ne modifie aucune donnée ; les chiffres sont des estimations liées à cet état, pas une transaction inter-domaines.

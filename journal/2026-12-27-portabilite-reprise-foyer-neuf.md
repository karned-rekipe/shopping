# 2026-12-27 — Reprise des courses dans un foyer neuf

## Contexte
La stratégie de foyer vide refusait un rejeu ou une reprise après création
partielle de fournisseurs ou de listes de courses.

## Changement
Le flux et son checksum sont validés avant toute écriture. Une cible vide ou un
sous-ensemble déjà identique à l'archive peut être repris ; tout objet
supplémentaire ou différent bloque l'import avant écriture. Le fichier reçu
par l'API est réutilisé sans créer une seconde copie.

## Impact
La reprise ne supprime ni n'écrase de données existantes. Elle ne constitue pas
une transaction entre domaines ; l'orchestrateur conserve la stratégie de foyer
neuf désactivée tant que le parcours complet n'est pas prêt.

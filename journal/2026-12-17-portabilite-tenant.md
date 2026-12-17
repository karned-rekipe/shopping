# 2026-12-17 — Contrat de portabilité Shopping

## Contexte

La portabilité complète d'un tenant exige un contrat public indépendant du
schéma de stockage interne pour fournisseurs et listes de courses.

## Changement

Ajout des routes machine d'export, de simulation et d'import, protégées par le
scope OAuth2 `tenant:portability`, un tenant canonique explicite et un checksum
SHA-256 vérifié avant écriture. Les fournisseurs précèdent les listes dans le flux. Les écritures restent dans les services applicatifs et les collisions sont explicites.

## Impact

Nouvelles routes `/v1/portability/*`, schéma `1.0`, tests d'isolation,
d'intégrité et de rejeu. Aucun endpoint utilisateur existant ni schéma MongoDB
n'est modifié.

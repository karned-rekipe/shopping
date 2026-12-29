# 2026-12-29 — Index de portabilité Shopping

## Contexte

La validation et l'application conservaient les UUID et positions de chaque
objet du fichier en mémoire, même lorsque les données étaient lues en flux.

## Changement

La détection des doublons utilise un index SQLite temporaire privé et
l'application relit le fichier séquentiellement au lieu de conserver ses
positions. Le fichier et l'index sont nettoyés en fin d'opération ou d'erreur.

## Impact

Les règles de collision et les réponses sont inchangées. Ce changement ne borne
pas la liste des collisions, la taille d'un objet individuel ou les autres
services. Les fichiers temporaires suivent le stockage temporaire configuré
pour le service ; leur chiffrement reste à traiter indépendamment.

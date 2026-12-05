# Phase 9 — finalisation et livraison (dernière phase)

Cette phase est la dernière étape de développement d'ARES. Son objectif est
de livrer une version stable à partir des fonctions déjà présentes, pas
d'ouvrir un nouveau cycle de fonctionnalités.

## Périmètre fermé

1. Vérifier le parcours complet de découverte, synchronisation API, contrôle
   du périmètre, analyse locale et génération du rapport.
2. Vérifier l'intégration du modèle Ollama/Qwen pour les réponses RAG citées.
   La génération reste une aide documentaire : elle ne confirme jamais une
   vulnérabilité et ne modifie ni les scores, ni les autorisations, ni le
   périmètre.
3. Vérifier les échecs de connexion, les identifiants absents, les données
   API incomplètes, les changements de périmètre et les reprises après erreur.
4. Corriger les bugs et avertissements réellement observés.
5. Valider les tests automatisés sous Ubuntu et Windows, puis les scénarios
   d'installation et de démarrage sur un environnement propre.
6. Corriger la documentation pour qu'elle décrive exactement les commandes
   et les limites livrées.
7. Préparer une livraison reproductible. La publication et l'intégration dans
   `main` restent soumises à l'accord explicite du mainteneur.

## Critères de sortie

ARES est déclaré terminé lorsque :

- les trois connecteurs chercheurs synchronisent les programmes accessibles
  sans confondre visibilité, invitation et autorisation ;
- une mission ne démarre qu'après validation humaine de la politique et du
  périmètre courant ;
- l'analyse locale et le rapport fonctionnent sans dépendre de Qwen ;
- Qwen, lorsqu'il est disponible, produit uniquement des réponses RAG
  accompagnées de citations vérifiables, sinon ARES fournit les extraits
  documentaires sans génération ;
- les échecs sont visibles, journalisés sans secrets et ne détruisent pas les
  données déjà importées ;
- la suite de tests est verte sur les plateformes CI définies et les
  instructions d'installation sont vérifiées ;
- aucune issue bloquante connue ne reste ouverte.

## Limites de sécurité qui ne changent pas

Aucune synchronisation de plateforme ne prouve une autorisation de test.
Aucune action active n'est exécutée sans périmètre approuvé et confirmation
humaine explicite. ARES ne doit pas élargir automatiquement un périmètre,
exploiter une cible, contourner une authentification, extraire des données,
installer une persistance ou soumettre un rapport.

Aucun nouvel objectif fonctionnel ne sera ajouté après cette phase. Les
corrections de sécurité et de compatibilité nécessaires à la stabilité restent
possibles, mais elles ne constituent pas une nouvelle phase.

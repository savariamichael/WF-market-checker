# WF Market checker

Outil léger sur Windows pour surveiller visuellement l'arrivée de nouveaux messages privés (PM) dans **Warframe** (utile pour les échanges via **Warframe.market**) et déclencher une alerte sonore ainsi qu'une notification **Discord** avec mention.

## Fonctionnalités

* **Détection visuelle non intrusive** : analyse la luminosité moyenne d'une zone précise de l'écran via `mss` et `numpy` lorsqu'un nouveau message apparaît.
* **Calibration rapide au curseur** : place ton curseur sur la zone cible et appuie sur **F2** (par défaut) pour enregistrer automatiquement les coordonnées (`top`, `left`), la luminosité de référence et le seuil d'alerte calculé avec ton `+delta`.
* **Activation / désactivation rapide** : bascule la surveillance à tout moment avec **F3** (par défaut) ou via le bouton **Activer / Désactiver** dans l'interface.
* **Raccourcis clavier personnalisables** : onglet **Keybinds** permettant de modifier les touches de capture et d'activation/désactivation.
* **Alertes Discord & sonores** : envoie une notification via un **Webhook Discord** (avec mention `<@ID>` optionnelle et bouton de test intégré) accompagnée d'un bip sonore système.
* **Filtre de fenêtre active** : option pour surveiller uniquement lorsque **Warframe** est la fenêtre au premier plan.
* **Outil de diagnostic** : bouton **Lire & debug_zone.png** pour vérifier la luminosité instantanée et exporter une capture de la zone surveillée afin de valider le cadrage.
* **Stockage local** : tous les paramètres (Webhook, ID Discord, zone, luminosité de référence, keybinds) sont enregistrés localement dans `config.json`.

## Respect des ToS et confidentialité

* **Aucun accès à la mémoire ou aux fichiers du jeu** : le programme ne lit pas la mémoire de Warframe, n'injecte aucun code, ne modifie aucun fichier du jeu et n'automatise aucune action/input en jeu. Il se contente de lire une petite zone d'affichage à l'écran, comme le ferait un overlay ou un outil de capture classique.
* **100 % local et sans télémétrie** : aucune donnée n'est envoyée vers un serveur tiers autre que l'URL de Webhook Discord que tu configures toi-même. Ton `config.json` reste sur ton PC et est ignoré par Git (`.gitignore`).

## Utilisation

1. Télécharge `WF Market checker.exe` dans la section **Releases** de ce dépôt.
2. Lance l'application et renseigne ton **URL Webhook** et ton **ID Discord** dans l'onglet **Webhook & ID**, puis clique sur **Sauvegarder**.
3. Dans l'onglet **Zone & Luminosité**, ajuste la largeur/hauteur et la hausse minimale (`+delta`) si besoin, place ton curseur sur la zone à surveiller et appuie sur **F2**.
4. Appuie sur **F3** (ou clique sur **Activer**) pour lancer la surveillance.

## Compiler depuis les sources (optionnel)

```powershell
pip install -r requirements.txt
pyinstaller --noconsole --onefile --collect-all pynput --icon="icon.ico" --add-data "icon.ico;." --name "WF Market checker" alerte_wf.py
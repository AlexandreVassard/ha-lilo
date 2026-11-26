# Prêt à Pousser Lilo pour Home Assistant

Intégration Home Assistant pour piloter en Bluetooth le potager d'intérieur
**Lilo** de Prêt à Pousser : intensité de la lampe et horaires d'éclairage,
sans l'application officielle ni le cloud.

Elle vise les Lilo récents, qui annoncent le service BLE
`c9d9bfe1-324c-4b79-bbaf-8a473e6540ec` (nom Bluetooth `Lilo…`). Les anciens
modèles (service `53e11631-…`, gérés par
[assistant-lilo](https://github.com/jzarca01/assistant-lilo)) ne sont pas pris
en charge.

## Entités

| Entité | Rôle |
|---|---|
| `light.lilo…` | Lampe : allumée/éteinte et intensité (0–100 % côté Lilo) |
| `time.lilo…_allumage` | Heure à laquelle Home Assistant allume la lampe chaque jour |
| `time.lilo…_extinction` | Heure à laquelle Home Assistant éteint la lampe chaque jour |
| `button.lilo…_actualiser` | Relit le Lilo (après un changement fait dans l'application) |

## Fonctionnement

Le Lilo n'a pas de commande « allumer/éteindre » : il s'éclaire à l'intensité
enregistrée, mais seulement entre ses heures d'allumage et d'extinction.
L'intégration le garde donc en mode manuel avec une plage couvrant toute la
journée (00:00 → 24:00, comme les boutons « Éteindre » et « Rallumer » de
l'application). Seule l'intensité décide alors s'il éclaire, et c'est **Home
Assistant qui tient le planning** :

- à l'heure d'allumage, il rallume la lampe à la dernière intensité utilisée ;
- à l'heure d'extinction, il l'éteint (intensité 0) ;
- allumer ou éteindre à la main entre les deux ne dure que jusqu'au prochain
  horaire : le planning continue chaque jour ;
- si le Lilo est injoignable à l'heure dite, l'ordre est retenté chaque minute,
  cinq fois au plus.

Les horaires et l'intensité d'allumage sont enregistrés dans Home Assistant
(options de l'intégration) : les entités `time` restent disponibles même si le
Lilo est hors de portée. Au premier démarrage, l'intégration reprend les
horaires trouvés dans le Lilo (ou 08:00 → 20:00 s'il n'en avait pas). Si Home
Assistant est arrêté au moment d'un horaire, celui-ci est sauté : au
redémarrage, l'état de la lampe n'est pas forcé, pour ne pas écraser un
réglage fait à la main.

Le mode automatique du Lilo n'est pas utilisé. Un changement fait depuis
l'application officielle (mode, horaires) est annulé à la connexion suivante,
qui remet le mode manuel et la plage de toute la journée.

Les LED du Lilo clignotent à chaque connexion Bluetooth. L'intégration ne
l'interroge donc pas en continu ; elle ne s'y connecte que :

- au démarrage de Home Assistant ;
- à chaque allumage ou extinction, programmé ou manuel, au moment même où la
  lampe change d'état ;
- sur appui du bouton *Actualiser*.

À chaque connexion, l'horloge interne du Lilo est recalée sur celle de Home
Assistant si elle a dérivé de plus d'une minute.

Les modes de l'application ne sont que des préréglages des réglages internes :

| Application | Intensité | Allumage | Extinction |
|---|---|---|---|
| Mode automatique | 100 | 06:00 | 22:00 |
| Éteindre le potager | 0 | 00:00 | 23:59 |
| Rallumer | 100 | 00:00 | 23:59 |
| Mode manuel | au choix | au choix | au choix |

## Installation

### HACS

1. HACS → menu ⋮ → *Dépôts personnalisés* → ajouter
   `https://github.com/AlexandreVassard/ha-lilo`, catégorie *Intégration*.
2. Installer **Prêt à Pousser Lilo**, puis redémarrer Home Assistant.

### Manuelle

Copier `custom_components/lilo` dans le dossier `config/custom_components/` de
Home Assistant, puis redémarrer.

### Configuration

Le Lilo est découvert automatiquement par l'intégration Bluetooth (adaptateur
local ou proxy ESPHome) : Paramètres → Appareils et services → *Découvert*. On
peut aussi l'ajouter à la main via *Ajouter une intégration* → *Prêt à Pousser
Lilo*.

Le Lilo n'accepte qu'une connexion Bluetooth à la fois. L'intégration se
connecte brièvement puis se déconnecte, mais tant que l'application officielle
est ouverte, Home Assistant ne peut pas joindre le Lilo.

## Protocole

Toutes les caractéristiques appartiennent au service
`c9d9bfe1-324c-4b79-bbaf-8a473e6540ec` et suivent le motif
`c9d9bfXX-324c-4b79-bbaf-8a473e6540ec`.

| XX | Accès | Contenu |
|---|---|---|
| `e2` | lecture, écriture, notification | Horloge, secondes depuis minuit (uint32 LE) |
| `e3` | lecture, écriture | Inconnu (`0xc3` observé) |
| `e4` | lecture, écriture | Mode (uint8) : `0xc3` manuel, `0xb2` automatique |
| `e5`, `e6` | lecture, écriture | Intensité 0–100 (uint8), 0 = éteint |
| `e7`, `e8` | lecture, écriture | Allumage, secondes depuis minuit (uint32 LE) |
| `e9`, `ea` | lecture, écriture | Extinction, secondes depuis minuit (uint32 LE ; 86400 accepté = 24:00) |
| `eb` | lecture | Inconnu (`0x06` observé) |
| `ec` | lecture, écriture | Inconnu (`0` observé) |

Chaque réglage est stocké en double, et l'application écrit les deux copies.
Le firmware arrondit les heures à la minute (23:59:59 écrit est relu 86400).
`tools/snapshot.sh` relève toutes ces valeurs avec `bluetoothctl`, ce qui aide
à décoder le reste du protocole :

```sh
ssh homeassistant 'bash -s' < tools/snapshot.sh ED:E7:3E:59:7D:D6
```

## Logos

Le dossier `custom_components/lilo/brand` contient le logo et l'icône de
Prêt à Pousser, repris de [pretapousser.com](https://pretapousser.com/) pour
illustrer l'intégration (Home Assistant 2026.3 ou plus récent). Ce sont des
marques de Prêt à Pousser ; ce projet n'est ni affilié à Prêt à Pousser ni
soutenu par la marque.

"""Robot de la semaine : combien de restos, bars, cinémas, parcs… partout en France, par carrés de 0,05° (≈ 5 km).

Source : extrait France d'OpenStreetMap (Geofabrik), déjà filtré par osmium sur les étiquettes utiles.
L'appli additionne les carrés dont le centre est dans le rayon choisi : plus besoin d'interroger les serveurs
publics Overpass, souvent saturés, pour l'accueil.

Sorties :
- lieux/v1/comptes/{lat}_{lon}.json (tuile de 1°) = {"i_j": [n par rubrique]} et lieux/v1/index.json (accueil) ;
- les lieux eux-mêmes, pour composer les programmes :
  lieux/v1/t/{i}_{j}.json (restos, sur le pouce, bars, cafés ; carrés de 0,05°, i = floor(lat × 20)) et
  lieux/v1/s/{i}_{j}.json (tout le reste ; carrés de 0,1°, i = floor(lat × 10)). Chaque lieu = [id, lat, lon, {étiquettes abrégées}] ;
- une sélection légère pour les grands rayons (jusqu'à 50 km) : lieux/v1/r/{i}_{j}.json (carrés de 0,1°, au plus
  quelques lieux par rubrique et par carré, ceux qui ont des horaires d'abord), pour que l'appli propose des adresses
  dans toute la zone choisie sans télécharger toute une région (demande de Greg, 6 nov. 2026).

Usage : python3 outils/lieux.py france-filtre.osm.pbf dossier_sortie
"""

import json
import math
import re
import os
import sys

import osmium

PAS = 0.05  # taille d'un carré, en degrés
PAR_DEGRE = round(1 / PAS)

# Même ordre et mêmes identifiants que RUBRIQUES dans l'appli (src/lib/inventaire-outils.ts).
# Les rubriques ajoutées vont toujours à la fin (les anciennes versions de l'appli lisent les nombres par position).
RUBRIQUES = ['restos', 'pouce', 'bars', 'cafes', 'boites', 'cinemas', 'jeux', 'sensations', 'scenes', 'musees', 'parcs', 'vues', 'plages', 'stades', 'detente', 'domaines', 'boutiques']
RANG = {r: i for i, r in enumerate(RUBRIQUES)}

# Rubriques « à table » (fichiers t/, lus dans un petit rayon) ; les autres vont dans s/.
TABLE = {'restos', 'pouce', 'bars', 'cafes'}

# Sélection légère (grands rayons) : nombre maximal de lieux gardés par rubrique dans un carré de 0,1°.
SELECTION = {'restos': 10, 'pouce': 3, 'bars': 6, 'cafes': 3}
SELECTION_AUTRES = 5

# Étiquettes gardées pour l'appli, sous un nom court (longueur maximale).
ETIQUETTES = {
    'name': ('n', 80), 'amenity': ('am', 30), 'leisure': ('le', 30), 'tourism': ('to', 30), 'sport': ('sp', 30),
    'natural': ('na', 30), 'cuisine': ('cu', 40), 'opening_hours': ('oh', 160),
    'addr:housenumber': ('hn', 12), 'addr:street': ('st', 80), 'addr:city': ('ci', 60),
    'craft': ('cr', 30), 'shop': ('sh', 30), 'website': ('w', 160), 'brand': ('br', 40),
    # Lus par l'appli pour reconnaître canoë (location), caves avec dégustation et bains.
    'rental': ('re', 30), 'tasting': ('ta', 10), 'bath:type': ('bt', 20),
    # Spas et salons de massage (demande de Greg, 10 nov. 2026).
    'beauty': ('be', 20), 'massage': ('ma', 20),
    # Numéro du lieu : bouton « Appeler » (réserver, annuler) de l'appli (demande de Greg, 9 déc. 2026).
    'phone': ('ph', 40),
}


def abreger(tags):
    court = {c: tags.get(long)[:maxi] for long, (c, maxi) in ETIQUETTES.items() if tags.get(long)}
    # Site du lieu (bouton « Site du lieu » de l'appli) : beaucoup de lieux le rangent dans contact:website.
    if 'w' not in court:
        site = tags.get('contact:website') or tags.get('url')
        if site:
            court['w'] = site[:160]
    if 'ph' not in court:
        # Toutes les façons d'écrire un numéro dans OpenStreetMap (demande de Greg, 13 déc. 2026 : un max de numéros).
        tel = next((tags.get(k) for k in ('contact:phone', 'contact:mobile', 'phone:mobile', 'mobile',
                                          'telephone', 'contact:telephone', 'phone:FR', 'phone_1')
                    if tags.get(k)), None)
        if tel:
            court['ph'] = tel[:40]
    return court


def rubrique(t):
    """Rubrique d'un objet OSM d'après ses étiquettes (None si sans intérêt)."""
    nom = t.get('name')
    amenity, leisure, tourism, sport = t.get('amenity'), t.get('leisure'), t.get('tourism'), t.get('sport')
    if tourism == 'viewpoint':
        return 'vues'
    if not nom:
        return None
    if amenity == 'restaurant':
        return 'restos'
    if amenity == 'fast_food':
        return 'pouce'
    if amenity in ('bar', 'pub'):
        return 'bars'
    if amenity == 'cafe':
        return 'cafes'
    if amenity == 'nightclub':
        return 'boites'
    if amenity == 'cinema':
        return 'cinemas'
    if amenity in ('theatre', 'arts_centre', 'music_venue'):
        return 'scenes'
    if leisure in ('bowling_alley', 'escape_game', 'amusement_arcade', 'miniature_golf') or sport == 'laser_tag':
        return 'jeux'
    if amenity == 'karaoke_box':
        return 'jeux'
    if sport in ('karting', 'paintball', 'climbing_adventure') or leisure in ('water_park', 'trampoline_park', 'ice_rink', 'horse_riding'):
        return 'sensations'
    if sport == 'climbing' and leisure == 'sports_centre':
        return 'sensations'
    if sport in ('canoe', 'kayak') and (leisure == 'sports_centre' or t.get('rental')):
        return 'sensations'
    if tourism in ('theme_park', 'zoo', 'aquarium'):
        return 'sensations'
    if tourism in ('museum', 'gallery') or amenity == 'planetarium':
        return 'musees'
    if leisure == 'sauna' or (amenity == 'public_bath' and t.get('bath:type') in ('thermal', 'hammam', 'onsen')):
        return 'detente'
    if leisure == 'spa' or t.get('beauty') == 'spa' or (t.get('shop') == 'massage' and t.get('massage') != 'erotic'
            and not re.search(r'[ée]rotique|tantr|naturist|sensuel|happy end', t.get('name', ''), re.I)):
        return 'detente'
    if t.get('craft') in ('brewery', 'distillery'):
        return 'domaines'
    if sport in ('billiards', 'darts', 'axe_throwing') and amenity not in ('bar', 'pub', 'restaurant'):
        return 'jeux'
    if sport == 'shooting' and not re.search(r'club|association|f[ée]d[ée]ration|ligue|soci[ée]t[ée] de tir|gendarmerie|police|militaire', t.get('name', ''), re.I):
        return 'sensations'
    if t.get('craft') == 'winery' or (t.get('shop') == 'wine' and t.get('tasting') == 'yes'):
        return 'domaines'
    if leisure in ('park', 'garden') and t.get('access') != 'private':
        return 'parcs'
    if t.get('natural') == 'beach' or leisure == 'beach_resort':
        return 'plages'
    # Centres commerciaux, grands magasins, villages de marque (zones commerciales).
    if t.get('shop') in ('mall', 'department_store', 'outlet'):
        return 'boutiques'
    if leisure == 'stadium':
        return 'stades'
    return None


def sorte(court):
    """Sorte d'un lieu de la sélection (étiquettes abrégées) : escalade, bowling, lancer de hache…"""
    return court.get('sp') or court.get('le') or court.get('am') or court.get('to') or court.get('cr') or ''


def choisir(liste, n):
    """Les n lieux gardés d'une rubrique dans un carré : d'abord un de chaque sorte, puis les plus sûrs.

    Avant (2 déc. 2026), on prenait les 5 premiers avec horaires : dans un carré de Paris, 5 escape games,
    et jamais le lancer de hache ni le stand de tir, donc rien d'insolite pour qui cherche depuis la banlieue.
    """
    # Ceux qui ont des horaires puis une adresse passent devant (plus sûrs pour un programme).
    liste.sort(key=lambda l: (not l[3].get('oh'), not l[3].get('st'), l[0]))
    premiers, sortes = [], set()
    for l in liste:
        s = sorte(l[3])
        if s not in sortes and len(premiers) < max(n, 10):
            sortes.add(s)
            premiers.append(l)
    pris = {l[0] for l in premiers}
    return premiers + [l for l in liste if l[0] not in pris][: max(0, n - len(premiers))]


class Compteur(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.tuiles = {}
        self.total = [0] * len(RUBRIQUES)
        self.lieux = {}
        self.selection = {}

    def garder(self, r, ident, lat, lon, tags):
        if r is None:
            return
        # Manger/boire : carrés plus fins (0,05°), car très nombreux en ville et cherchés dans un petit rayon.
        if r in TABLE:
            cle = f't/{math.floor(lat * 20)}_{math.floor(lon * 20)}'
        else:
            cle = f's/{math.floor(lat * 10)}_{math.floor(lon * 10)}'
        lieu = [ident, round(lat, 5), round(lon, 5), abreger(tags)]
        self.lieux.setdefault(cle, []).append(lieu)
        self.selection.setdefault(f'r/{math.floor(lat * 10)}_{math.floor(lon * 10)}', {}).setdefault(r, []).append(lieu)

    def ajouter(self, r, lat, lon):
        if r is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return
        i, j = math.floor(lat * PAR_DEGRE), math.floor(lon * PAR_DEGRE)
        cle_tuile = f'{math.floor(lat)}_{math.floor(lon)}'
        cle_carre = f'{i - math.floor(lat) * PAR_DEGRE}_{j - math.floor(lon) * PAR_DEGRE}'
        carres = self.tuiles.setdefault(cle_tuile, {})
        compte = carres.setdefault(cle_carre, [0] * len(RUBRIQUES))
        compte[RANG[r]] += 1
        self.total[RANG[r]] += 1

    def node(self, n):
        if n.location.valid():
            r = rubrique(n.tags)
            self.ajouter(r, n.location.lat, n.location.lon)
            self.garder(r, f'n{n.id}', n.location.lat, n.location.lon, n.tags)

    def way(self, w):
        r = rubrique(w.tags)
        if r is None:
            return
        # Point représentatif : moyenne des nœuds (suffisant pour savoir dans quel carré il tombe).
        pts = [(n.lat, n.lon) for n in w.nodes if n.location.valid()]
        if pts:
            lat, lon = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            self.ajouter(r, lat, lon)
            self.garder(r, f'w{w.id}', lat, lon, w.tags)


def main():
    source, dossier = sys.argv[1], sys.argv[2]
    c = Compteur()
    c.apply_file(source, locations=True, idx='flex_mem')
    total = sum(c.total)
    if total < 100000:
        # Garde-fou : un fichier source tronqué ne doit pas remplacer les chiffres publiés.
        sys.exit(f'Trop peu de lieux ({total}) : rien n’est publié.')
    sortie = os.path.join(dossier, 'lieux', 'v1')
    os.makedirs(os.path.join(sortie, 'comptes'), exist_ok=True)
    for cle, carres in c.tuiles.items():
        # Carrés vides de 0 retirés : on n'écrit que les nombres utiles.
        with open(os.path.join(sortie, 'comptes', f'{cle}.json'), 'w', encoding='utf-8') as f:
            json.dump(carres, f, separators=(',', ':'))
    for cle, liste in c.lieux.items():
        os.makedirs(os.path.join(sortie, os.path.dirname(cle)), exist_ok=True)
        with open(os.path.join(sortie, f'{cle}.json'), 'w', encoding='utf-8') as f:
            json.dump(liste, f, ensure_ascii=False, separators=(',', ':'))
    for cle, par_rubrique in c.selection.items():
        garde = []
        for r, liste in par_rubrique.items():
            garde += choisir(liste, SELECTION.get(r, SELECTION_AUTRES))
        os.makedirs(os.path.join(sortie, 'r'), exist_ok=True)
        with open(os.path.join(sortie, f'{cle}.json'), 'w', encoding='utf-8') as f:
            json.dump(garde, f, ensure_ascii=False, separators=(',', ':'))
    index = {
        'source': 'OpenStreetMap (contributeurs, licence ODbL), extrait Geofabrik',
        'pas': PAS,
        'rubriques': RUBRIQUES,
        'totaux': dict(zip(RUBRIQUES, c.total)),
        'tuiles': sorted(c.tuiles),
        'carres_lieux': len(c.lieux),
        'carres_selection': len(c.selection),
    }
    with open(os.path.join(sortie, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    print(json.dumps(index['totaux'], ensure_ascii=False))


if __name__ == '__main__':
    main()

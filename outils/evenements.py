"""Robot de nuit : événements à venir en France, tirés du fichier quotidien DATAtourisme (licence ouverte Etalab 2.0).

Garde les événements des 60 prochains jours, leur donne un genre (fête, concert, spectacle, marché, auto/moto,
expo, dégustation), et publie des tuiles de 1° × 1° : evenements/v1/{lat}_{lon}.json, plus index.json.
Les événements « mis en avant » (payés par l'organisateur) sont lus dans outils/en-avant.json.

Usage : python3 outils/evenements.py fichier.csv dossier_sortie [AAAA-MM-JJ]
"""

import collections
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import unicodedata

import openagenda
import paris
from positions import Departements, commune_et_code

HORIZON_JOURS = 60
# Au-delà, c'est une offre permanente (visite, atelier toute l'année), pas un événement.
DUREE_MAX_JOURS = 21

CORE = 'https://www.datatourisme.fr/ontology/core#'

# Genre par catégorie DATAtourisme (ordre = priorité).
PAR_CATEGORIE = [
    ('fete', {'TraditionalCelebration', 'LocalAnimation', 'Carnival', 'SocialEvent'}),
    ('concert', {'Concert', 'Festival'}),
    ('spectacle', {'ShowEvent', 'TheaterEvent', 'ScreeningEvent', 'DanceEvent', 'CircusEvent', 'Recital'}),
    ('marche', {'Market', 'SaleEvent', 'GarageSale', 'FairOrShow'}),
    ('expo', {'Exhibition', 'VisualArtsEvent'}),
    ('degustation', {'Tasting'}),
]

# Mots-clés du nom (sans accents, minuscules) : priment sur les catégories.
PAR_MOTS = [
    # Sport à regarder (tous sports, demande de Greg, 6 nov. 2026) ; les « SportsEvent » seuls restent écartés.
    ('sport', r"\b(match(s)? (de |d.)?(rugby|handball|hand|basket(ball)?|volley(ball)?|hockey|football|foot|water-polo)|rencontre (de |d.)?(rugby|handball|basket|volley|hockey)|courses? (camarguaises?|landaises?|hippiques?|de trot|de galop|de taureaux)|reunion hippique|hippodrome|gala de boxe|combats? de (boxe|mma|catch)|meeting d.athletisme|jumping|concours (de saut d.obstacles|hippique|complet)|tournoi (international )?de (tennis|rugby|basket|volley|handball|padel)|open de tennis|championnat de france|coupe de france|catch|roller derby|joutes? nautiques?|joutes languedociennes|pelote basque|cesta punta|top 14|pro d2|starligue|betclic elite|ligue magnus)\b"),
    ('auto', r"\b(voitures?|automobiles?|salon auto|bourse auto|moto(s|rs)?|tuning|car ?meet|rassemblement (de |d.)?(vehicules|voitures|motos|vespa|2cv|youngtimers?|americaines?)|retromobile|salon de l.auto|rallye auto|vehicules anciens|belles mecaniques|us cars?)\b"),
    ('fete', r"\b(fete foraine|foire|feria|bodega|abrivado|bandido|fete votive|fete du village|carnaval|corso|fete locale|fete patronale|fete de la (biere|musique)|festivites|guinguette|bal\b)"),
    ('concert', r"\b(concerts?|festival|dj set|live music|musique live|orchestre)\b"),
    ('marche', r"\b(brocantes?|vide[- ]greniers?|marche de noel|marche nocturne|puces|bourse aux)\b"),
]

# Sans intérêt pour une sortie (stages, conférences, ateliers pour enfants…), sauf si le nom dit clairement le contraire.
# Les « SportsEvent » sont écartés : la catégorie sert surtout aux randonnées et visites de domaines.
EXCLURE = {'Traineeship', 'Conference', 'BusinessEvent', 'Practice', 'ChildrensEvent', 'Rambling', 'OpenDay'}


def sans_accents(texte):
    return unicodedata.normalize('NFD', texte).encode('ascii', 'ignore').decode().lower()


def lire_periodes(texte, debut, fin):
    """« 2026-10-17<->2026-10-18|2026-10-24<->2026-10-24 » → périodes coupées à la fenêtre [debut, fin]."""
    periodes = []
    for morceau in (texte or '').split('|'):
        m = re.match(r'\s*(\d{4}-\d{2}-\d{2})\S*\s*<->\s*(\d{4}-\d{2}-\d{2})', morceau)
        if not m:
            continue
        a = dt.date.fromisoformat(m.group(1))
        b = dt.date.fromisoformat(m.group(2))
        if b < a or (b - a).days > DUREE_MAX_JOURS or b < debut or a > fin:
            continue
        periodes.append([max(a, debut).isoformat(), min(b, fin).isoformat()])
    return periodes


# Sport qu'on pratique soi-même (cours, stages…) : pas un spectacle sportif.
SPORT_PRATIQUE = r"\b(initiation|stage|cours|entrainement|ecole de|decouverte du|portes ouvertes|inscriptions?)\b"

# Sorties pour enfants : pas pour un date.
ENFANTS = r"\b(heure du conte|contes? pour|jeune public|enfants?|tout[- ]petits|bebes?|p.tits|des \d+ ?ans|kids)\b"


# Pas une sortie pour un date (retour de Greg, 11 nov. 2026 : « La guerre de 1870-1871 », « L'Heure du conte ») :
# conférences, lectures, ateliers, cérémonies, réunions…
PAS_UNE_SORTIE = (r"\b(lectures?|bibliotheque|mediatheque|conferences?|causerie|rencontre[- ]debat|debat|colloque|"
                  r"seminaire|atelier|stage|cours|formation|reunion|assemblee|permanence|ceremonie|commemoration|"
                  r"armistice|messe|culte|priere|don du sang|ludotheque|scolaire|guerre|familles?)\b")


def genre_par_nom(nom):
    """Ce que le nom dit : None = à écarter (enfants, conférence, stage…), '' = rien de spécial, sinon le genre."""
    texte = sans_accents(nom)
    if re.search(ENFANTS, texte) or re.search(PAS_UNE_SORTIE, texte):
        return None
    for g, motif in PAR_MOTS:
        if re.search(motif, texte):
            if g == 'sport' and re.search(SPORT_PRATIQUE, texte):
                return None
            return g
    return ''


def genre(nom, categories):
    par_nom = genre_par_nom(nom)
    if par_nom is None or par_nom:
        return par_nom
    noms = {c.split('#')[-1] for c in categories.split('|') if c.startswith(CORE)}
    if noms & EXCLURE:
        return None
    for g, liste in PAR_CATEGORIE:
        if noms & liste:
            return g
    return None


def premier_lien(contacts):
    for m in re.finditer(r'https?://[^\s<>#|]+', contacts or ''):
        return m.group(0)
    return None


def nettoyer(texte, maxi):
    texte = re.sub(r'\s+', ' ', texte or '').strip()
    return texte if len(texte) <= maxi else texte[: maxi - 1].rstrip() + '…'


def tuile(lat, lon):
    return f'{math.floor(lat)}_{math.floor(lon)}'


def construire(chemin_csv, aujourdhui):
    deps = Departements().lire_csv(chemin_csv)
    debut = aujourdhui
    fin = aujourdhui + dt.timedelta(days=HORIZON_JOURS)
    csv.field_size_limit(10**9)
    tuiles = {}
    vus = set()
    compte = {}
    with open(chemin_csv, encoding='utf-8', newline='') as f:
        for ligne in csv.DictReader(f):
            try:
                lat = float(ligne['Latitude'])
                lon = float(ligne['Longitude'])
            except (KeyError, ValueError):
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            nom = nettoyer(ligne.get('Nom_du_POI'), 100)
            if not nom:
                continue
            g = genre(nom, ligne.get('Categories_de_POI', ''))
            if not g:
                continue
            periodes = lire_periodes(ligne.get('Periodes_regroupees'), debut, fin)
            if not periodes:
                continue
            ident = (ligne.get('URI_ID_du_POI') or '').rsplit('/', 1)[-1][:40] or f'{lat:.4f},{lon:.4f},{nom}'
            # Même événement publié par deux offices de tourisme : on le garde une fois.
            cp, commune = commune_et_code(ligne.get('Code_postal_et_commune'))
            # Position ailleurs que dans le département du code postal (« Marché de Noël de Flers » posé à Paris) : écarté.
            if not deps.coherent(cp, lat, lon):
                continue
            cle = (sans_accents(nom), round(lat, 3), round(lon, 3), periodes[0][0])
            if cle in vus:
                continue
            vus.add(cle)
            evenement = {
                'id': ident,
                'nom': nom,
                'genre': g,
                'lat': round(lat, 5),
                'lon': round(lon, 5),
                'commune': nettoyer(commune, 60),
                'adresse': nettoyer(ligne.get('Adresse_postale'), 120),
                'periodes': periodes,
                'description': nettoyer(ligne.get('Description'), 240),
            }
            lien = premier_lien(ligne.get('Contacts_du_POI'))
            if lien:
                evenement['lien'] = lien
            tuiles.setdefault(tuile(lat, lon), []).append(evenement)
            compte[g] = compte.get(g, 0) + 1
    print(f'Positions hors de leur département : {deps.ecartes} événements écartés')
    global DEPARTEMENTS
    DEPARTEMENTS = deps
    return tuiles, compte


DEPARTEMENTS = None


def ajouter_paris(tuiles, compte, chemin, aujourdhui):
    """Ajoute l'agenda de la Ville de Paris (voir paris.py). Renvoie la liste ajoutée (vide si le fichier manque ou est abîmé)."""
    if not chemin or not os.path.exists(chemin):
        return []
    fin = aujourdhui + dt.timedelta(days=HORIZON_JOURS)
    try:
        if chemin.endswith('veille.json'):
            # Agenda injoignable cette nuit : on reprend la liste publiée la veille, sans les jours passés.
            with open(chemin, encoding='utf-8') as f:
                liste = [e for e in json.load(f) if isinstance(e, dict)]
            for e in liste:
                e['periodes'] = [[max(p[0], aujourdhui.isoformat()), p[1]] for p in e.get('periodes', []) if p[1] >= aujourdhui.isoformat()]
            liste = [e for e in liste if e['periodes']]
        else:
            liste, _ = paris.lire(chemin, aujourdhui, fin, genre_par_nom, nettoyer, sans_accents, DUREE_MAX_JOURS)
    except (OSError, ValueError, KeyError, TypeError) as erreur:
        print(f'Agenda de Paris illisible ({erreur}) : ignoré.')
        return []
    # Un événement déjà donné par un office de tourisme au même endroit le même jour : gardé une fois.
    deja = {(sans_accents(e['nom']), round(e['lat'], 3), round(e['lon'], 3)) for l in tuiles.values() for e in l}
    ajoutes = []
    for e in liste:
        if (sans_accents(e['nom']), round(e['lat'], 3), round(e['lon'], 3)) in deja:
            continue
        tuiles.setdefault(tuile(e['lat'], e['lon']), []).append(e)
        compte[e['genre']] = compte.get(e['genre'], 0) + 1
        ajoutes.append(e)
    return ajoutes


def ajouter_openagenda(tuiles, compte, chemin, aujourdhui):
    """Ajoute les agendas publics OpenAgenda (voir openagenda.py). Un événement déjà donné par une autre source
    (même nom à moins d'1 km) est gardé une fois. Renvoie la liste ajoutée."""
    if not chemin or not os.path.exists(chemin):
        return []
    fin = aujourdhui + dt.timedelta(days=HORIZON_JOURS)
    try:
        if chemin.endswith('veille.json'):
            with open(chemin, encoding='utf-8') as f:
                liste = [e for e in json.load(f) if isinstance(e, dict)]
            for e in liste:
                e['periodes'] = [[max(p[0], aujourdhui.isoformat()), p[1]] for p in e.get('periodes', []) if p[1] >= aujourdhui.isoformat()]
            liste, ecartes = [e for e in liste if e['periodes']], {'liste de la veille': True}
        else:
            liste, _, ecartes = openagenda.lire(chemin, aujourdhui, fin, genre_par_nom, nettoyer, sans_accents, DUREE_MAX_JOURS,
                                                paris.periodes_depuis, PAS_UNE_SORTIE + '|' + paris.PAS_UNE_SORTIE, paris.PAS_UNE_SALLE,
                                                DEPARTEMENTS)
    except (OSError, ValueError, KeyError, TypeError) as erreur:
        print(f'OpenAgenda illisible ({erreur}) : ignoré.')
        return []
    print('OpenAgenda écartés :', json.dumps(ecartes, ensure_ascii=False))
    deja = {}
    for l in tuiles.values():
        for e in l:
            deja.setdefault(sans_accents(e['nom']), []).append((e['lat'], e['lon']))
    ajoutes = []
    for e in liste:
        if any(abs(a - e['lat']) < 0.01 and abs(b - e['lon']) < 0.014 for a, b in deja.get(sans_accents(e['nom']), [])):
            continue
        tuiles.setdefault(tuile(e['lat'], e['lon']), []).append(e)
        deja.setdefault(sans_accents(e['nom']), []).append((e['lat'], e['lon']))
        compte[e['genre']] = compte.get(e['genre'], 0) + 1
        ajoutes.append(e)
    return ajoutes


def ajouter_en_avant(tuiles, chemin, aujourdhui):
    """Événements payés par leur organisateur : marqués « sponsorise » (affichés « Mis en avant »)."""
    if not os.path.exists(chemin):
        return 0
    n = 0
    for e in json.load(open(chemin, encoding='utf-8')):
        if e.get('jusquau', '9999-12-31') < aujourdhui.isoformat():
            continue
        e = {k: v for k, v in e.items() if k != 'jusquau'}
        e['sponsorise'] = True
        tuiles.setdefault(tuile(e['lat'], e['lon']), []).append(e)
        n += 1
    return n


def ajouter_grands(tuiles, compte, chemin, aujourdhui):
    """Grands événements sportifs recopiés à la main chaque année (tennis…) : seulement les 60 prochains jours."""
    if not os.path.exists(chemin):
        return
    fin = (aujourdhui + dt.timedelta(days=HORIZON_JOURS)).isoformat()
    debut = aujourdhui.isoformat()
    for e in json.load(open(chemin, encoding='utf-8')):
        periodes = [[max(a, debut), min(b, fin)] for a, b in e['periodes'] if b >= debut and a <= fin]
        if not periodes:
            continue
        tuiles.setdefault(tuile(e['lat'], e['lon']), []).append({**e, 'periodes': periodes})
        compte[e['genre']] = compte.get(e['genre'], 0) + 1


def publier(tuiles, compte, dossier, aujourdhui, en_avant):
    sortie = os.path.join(dossier, 'evenements', 'v1')
    os.makedirs(sortie, exist_ok=True)
    for cle, liste in tuiles.items():
        liste.sort(key=lambda e: (not e.get('sponsorise'), e['periodes'][0][0]))
        with open(os.path.join(sortie, f'{cle}.json'), 'w', encoding='utf-8') as f:
            json.dump(liste, f, ensure_ascii=False, separators=(',', ':'))
    index = {
        'maj': aujourdhui.isoformat(),
        'source': 'DATAtourisme (licence ouverte Etalab 2.0) ; Que faire à Paris, Ville de Paris (licence ODbL) ; agendas publics OpenAgenda (licence ouverte)',
        'total': sum(len(l) for l in tuiles.values()),
        'en_avant': en_avant,
        'genres': compte,
        'tuiles': sorted(tuiles),
    }
    with open(os.path.join(sortie, 'index.json'), 'w', encoding='utf-8') as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    return index


if __name__ == '__main__':
    chemin, dossier = sys.argv[1], sys.argv[2]
    jour = dt.date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else dt.date.today()
    t, c = construire(chemin, jour)
    de_paris = ajouter_paris(t, c, os.environ.get('PARIS', ''), jour)
    d_openagenda = ajouter_openagenda(t, c, os.environ.get('OPENAGENDA') or os.environ.get('OPENAGENDA_VEILLE', ''), jour)
    ajouter_grands(t, c, os.path.join(os.path.dirname(__file__), 'grands-evenements.json'), jour)
    n = ajouter_en_avant(t, os.path.join(os.path.dirname(__file__), 'en-avant.json'), jour)
    i = publier(t, c, dossier, jour, n)
    if i['total'] < 1000:
        # Garde-fou : un fichier source vide ou cassé ne doit pas effacer les événements publiés.
        sys.exit(f"Trop peu d'événements ({i['total']}) : rien n'est publié.")
    # La liste de Paris est aussi rangée à part : reprise la nuit suivante si l'agenda de la Ville ne répond pas.
    with open(os.path.join(dossier, 'evenements', 'v1', 'paris-veille.json'), 'w', encoding='utf-8') as f:
        json.dump(de_paris, f, ensure_ascii=False, separators=(',', ':'))
    with open(os.path.join(dossier, 'evenements', 'v1', 'openagenda-veille.json'), 'w', encoding='utf-8') as f:
        json.dump(d_openagenda, f, ensure_ascii=False, separators=(',', ':'))
    i['paris'] = len(de_paris)
    i['openagenda'] = len(d_openagenda)
    print(json.dumps({k: v for k, v in i.items() if k != 'tuiles'}, ensure_ascii=False, indent=1))
    if os.environ.get('ESSAI'):
        villes = {'Lyon': (45.764, 4.8357), 'Villeurbanne': (45.7719, 4.8902), 'Grenoble': (45.1885, 5.7245),
                  'Annecy': (45.8992, 6.1294), 'Chambéry': (45.5646, 5.9178), 'Saint-Étienne': (45.4397, 4.3872),
                  'Valence': (44.9334, 4.8924), 'Montreuil': (48.8638, 2.4417), 'Saint-Denis': (48.9362, 2.3574),
                  'Versailles': (48.8049, 2.1204), 'Créteil': (48.7904, 2.4556), 'Cergy': (49.0364, 2.0761),
                  'Paris': (48.8566, 2.3522), 'Avignon': (43.9493, 4.8055), 'Nîmes': (43.8367, 4.3601)}
        semaine = [(jour + dt.timedelta(days=k)).isoformat() for k in range(14)]
        toutes = [e for l in t.values() for e in l]
        for v, (la, lo) in villes.items():
            proches = [e for e in toutes if abs(e['lat'] - la) < 0.09 and abs(e['lon'] - lo) < 0.13]
            par = [sum(1 for e in proches if any(a <= j <= b for a, b in e['periodes'])) for j in semaine]
            oa = sum(1 for e in proches if e['id'].startswith('oa-'))
            print(f'{v:14} 10 km : {len(proches):4} événements (OpenAgenda {oa:4}) · par jour sur 14 j : moy {sum(par)/14:.1f}, min {min(par)}')
        print('OPENAGENDA par genre :', json.dumps(dict(collections.Counter(e['genre'] for e in d_openagenda)), ensure_ascii=False))
        print('OPENAGENDA heures connues :', sum(1 for e in d_openagenda if 'heure' in e), '/', len(d_openagenda))
        for e in d_openagenda[:: max(1, len(d_openagenda) // 40)]:
            print('  ·', json.dumps({k: e[k] for k in ('nom', 'genre', 'commune', 'adresse', 'periodes', 'heure') if k in e}, ensure_ascii=False)[:300])
        par_jour, par_genre = {}, {}
        for e in de_paris:
            par_genre[e['genre']] = par_genre.get(e['genre'], 0) + 1
            for a, b in e['periodes']:
                d = dt.date.fromisoformat(a)
                while d <= dt.date.fromisoformat(b):
                    par_jour[d.isoformat()] = par_jour.get(d.isoformat(), 0) + 1
                    d += dt.timedelta(days=1)
        print('PARIS par genre :', json.dumps(par_genre, ensure_ascii=False))
        print('PARIS par jour (14 premiers) :', json.dumps(dict(sorted(par_jour.items())[:14])))
        salles = {}
        for e in de_paris:
            salles[e['adresse'].split(',')[0]] = salles.get(e['adresse'].split(',')[0], 0) + 1
        print('PARIS salles :', json.dumps(dict(sorted(salles.items(), key=lambda x: -x[1])[:60]), ensure_ascii=False))
        print('PARIS heures :', json.dumps(dict(sorted({h: sum(1 for e in de_paris if e.get('heure', '?')[:2] == h) for h in sorted({e.get('heure', '?')[:2] for e in de_paris})}.items()))))
        tuile_paris = os.path.join(dossier, 'evenements', 'v1', '48_2.json')
        print('Tuile 48_2 :', os.path.getsize(tuile_paris) if os.path.exists(tuile_paris) else 0, 'octets')
        for e in de_paris[:: max(1, len(de_paris) // 25)]:
            print('  ·', json.dumps({k: e[k] for k in ('nom', 'genre', 'commune', 'adresse', 'periodes', 'description', 'heure') if k in e}, ensure_ascii=False)[:420])

"""Événements de Paris : l'agenda « Que faire à Paris » de la Ville de Paris (données ouvertes, licence ODbL).

DATAtourisme (offices de tourisme) n'a presque rien en Île-de-France : 1 événement à 10 km de Paris sur 60 jours,
contre 41 à Lille. Cet agenda-là donne les concerts, pièces, spectacles, expos et brocantes de Paris, avec l'heure.
Ils sont rangés dans les mêmes tuiles que les autres événements : rien de nouveau à apprendre pour l'appli.

Fichier lu : l'export JSON du jeu « que-faire-a-paris- » d'opendata.paris.fr (téléchargé par le workflow).
"""
import collections
import datetime as dt
import json
import re

# Étiquettes de l'agenda qui disent « ce n'est pas une sortie pour un date ».
PAS_POUR_NOUS = {'Enfants', 'Atelier', 'Conférence', 'Santé', 'Senior', 'Prévention', 'Solidarité', 'Handicap', 'Innovation',
                 'Numérique', 'Sciences'}
SPECTACLE = {'Spectacle musical', 'Théâtre', 'Danse', 'Cirque', 'Humour', 'Ecrans'}
EXPO = {'Expo', 'Art contemporain', 'Peinture', 'Photo', 'Street-art'}

# Autour de Paris seulement (l'agenda déborde un peu sur la petite couronne).
LAT = (48.5, 49.2)
LON = (1.9, 2.9)


def genre_par_etiquettes(etiquettes):
    e = set(etiquettes)
    if e & PAS_POUR_NOUS:
        return None
    if 'Concert' in e:
        return 'concert'
    if e & SPECTACLE:
        return 'spectacle'
    if 'Brocante' in e:
        return 'marche'
    if 'Nuit' in e:
        return 'fete'
    if 'Gourmand' in e:
        return 'degustation'
    if e & EXPO:
        return 'expo'
    if 'Festival' in e:
        return 'spectacle'
    return None  # balades, sport à pratiquer, histoire, lectures… : pas des événements à proposer


def commune(ville, code_postal):
    """« Paris » ou « Paris 05 », « 75005 » → « Paris 5e » ; ailleurs, la ville telle quelle."""
    m = re.fullmatch(r'75(0|1)(\d\d)', (code_postal or '').strip())
    if m:
        n = int(m.group(2))
        if 1 <= n <= 20:
            return f'Paris {n}{"er" if n == 1 else "e"}'
    return (ville or '').strip()


# Pas une sortie à proposer, même rangé « concert » ou « spectacle » : jeux-concours, initiations, visites, estimations…
PAS_UNE_SORTIE = r"\b(gagnez|jeu[- ]concours|concours|initiation|demonstration|visite|estimation|inscriptions?|appel a|portes ouvertes|masterclass|repetition publique|audition|scene ouverte)\b"
# Lieux de quartier (animations d'associations, de bibliothèques, d'écoles) : pas ce qu'on cherche pour un date.
PAS_UNE_SALLE = r"\b(bibliotheque|mediatheque|ludotheque|maison de la vie associative|mvac|kiosque citoyen|paris anim|ehpad|hopital|ecole (maternelle|elementaire|primaire)|college|lycee|centre social|maison des associations|mairie)\b"


def jours_et_heures(occurrences, debut, fin):
    """« 2026-12-05T20:30:00+01:00_2026-12-05T22:00:00+01:00;… » → {jour: 'HH:MM'} (1re séance du jour), dans la fenêtre."""
    jours = {}
    for morceau in (occurrences or '').split(';'):
        m = re.match(r'\s*(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})', morceau)
        if not m:
            continue
        try:
            jour = dt.date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if debut <= jour <= fin:
            cle = jour.isoformat()
            if cle not in jours or m.group(2) < jours[cle]:
                jours[cle] = m.group(2)
    return jours


def periodes_depuis(jours):
    """Jours qui se suivent regroupés : ['2026-12-05', '2026-12-06', '2026-12-09'] → [[05, 06], [09, 09]]."""
    periodes = []
    for cle in sorted(jours):
        j = dt.date.fromisoformat(cle)
        if periodes and (j - dt.date.fromisoformat(periodes[-1][1])).days == 1:
            periodes[-1][1] = cle
        else:
            periodes.append([cle, cle])
    return periodes


def lire(chemin, debut, fin, genre_par_nom, nettoyer, sans_accents, duree_max):
    """Événements de l'agenda au format des tuiles. `genre_par_nom(nom)` = les règles communes du robot
    (None : à écarter ; '' : rien de spécial ; sinon le genre que le nom annonce)."""
    with open(chemin, encoding='utf-8') as f:
        fiches = json.load(f)
    if isinstance(fiches, dict):
        fiches = fiches.get('results') or []
    evenements, vus, compte = [], set(), collections.Counter()
    for fiche in fiches:
        if not isinstance(fiche, dict):
            continue
        nom = nettoyer(re.sub(r'<[^>]+>', ' ', fiche.get('title') or ''), 100)
        position = fiche.get('lat_lon') or {}
        try:
            lat, lon = float(position['lat']), float(position['lon'])
        except (KeyError, TypeError, ValueError):
            continue
        if not nom or not (LAT[0] <= lat <= LAT[1] and LON[0] <= lon <= LON[1]):
            continue
        par_nom = genre_par_nom(nom)
        salle = nettoyer(fiche.get('address_name'), 60)
        rue = nettoyer(fiche.get('address_street'), 70)
        if par_nom is None or re.search(PAS_UNE_SORTIE, sans_accents(nom)) or re.search(PAS_UNE_SALLE, sans_accents(salle)):
            continue
        if not salle and not rue:
            continue  # sans adresse, on ne sait pas où envoyer les gens
        etiquettes = [e.strip() for e in re.split(r'[;,]', fiche.get('qfap_tags') or '') if e.strip()]
        # Le sport de l'agenda, c'est du sport à pratiquer : gardé seulement si le nom annonce un match à regarder.
        g = par_nom if par_nom and not (set(etiquettes) & PAS_POUR_NOUS) else genre_par_etiquettes(etiquettes)
        if not g:
            continue
        jours = jours_et_heures(fiche.get('occurrences'), debut, fin)
        # Une expo ou une pièce jouée tous les jours pendant des mois : une offre permanente, pas un événement daté.
        periodes = [p for p in periodes_depuis(jours)
                    if (dt.date.fromisoformat(p[1]) - dt.date.fromisoformat(p[0])).days <= duree_max]
        if not periodes:
            continue
        gardes = {j: h for j, h in jours.items() if any(p[0] <= j <= p[1] for p in periodes)}
        cle = (sans_accents(nom), round(lat, 3), round(lon, 3), periodes[0][0])
        if cle in vus:
            continue
        vus.add(cle)
        # Une expo ouverte presque tous les jours de la fenêtre : une offre permanente (elle a ses semaines de 6 jours).
        if g == 'expo' and len(gardes) > duree_max:
            continue
        heure = collections.Counter(gardes.values()).most_common(1)[0][0]
        autres = {j: h for j, h in gardes.items() if h != heure}
        resume = nettoyer(re.sub(r'<[^>]+>', ' ', fiche.get('lead_text') or ''), 150)
        # La salle en tête de la description. L'heure, elle, est donnée à part (« heure », « heures ») : les versions de
        # l'appli qui ne la lisent pas encore placent l'événement comme les autres, sans annoncer une heure qu'elles ne suivent pas.
        entete = salle if salle and sans_accents(salle) not in sans_accents(nom) else ''
        evenement = {
            'id': f"qfap-{str(fiche.get('id') or '')[:30] or f'{lat:.4f},{lon:.4f}'}",
            'nom': nom,
            'genre': g,
            'lat': round(lat, 5),
            'lon': round(lon, 5),
            'commune': nettoyer(commune(fiche.get('address_city'), fiche.get('address_zipcode')), 60),
            'adresse': nettoyer(', '.join(x for x in [salle, rue] if x), 120),
            'periodes': periodes,
            'description': nettoyer('. '.join(x for x in [entete, resume] if x), 240),
        }
        # « 00:00 » = heure pas renseignée dans l'agenda.
        if heure != '00:00':
            evenement['heure'] = heure
        autres = {j: h for j, h in autres.items() if h != '00:00'}
        if autres:
            evenement['heures'] = autres
        if (fiche.get('price_type') or '').strip().lower() == 'gratuit':
            evenement['gratuit'] = True
        lien = fiche.get('url') or ''
        if re.match(r'https://[^\s<>]+$', lien):
            evenement['lien'] = lien
        evenements.append(evenement)
        compte[g] += 1
    return evenements, dict(compte)

"""Événements de toute la France publiés dans les agendas publics OpenAgenda (licence ouverte).

DATAtourisme (offices de tourisme) n'a presque rien autour de Lyon, Grenoble, Annecy, Saint-Étienne ou en banlieue
parisienne (contrôle du 6 déc. 2026 : 7 événements à 10 km de Lyon sur 60 jours, 0 à Grenoble). Les agendas
OpenAgenda (villes, salles, Shotgun pour les concerts et soirées…) donnent ces événements, avec l'heure.
Rangés dans les mêmes tuiles que les autres : rien de nouveau à apprendre pour l'appli.

Fichier lu : l'export JSON du jeu « evenements-publics-openagenda » de public.opendatasoft.com (téléchargé par le workflow).
"""
import collections
import datetime as dt
import json
import re

# Agendas qui ne publient pas de sorties pour un date : offres d'emploi, rencontres de célibataires, essais,
# bibliothèques, écoles, universités…
AGENDA_ECARTE = (r"france travail|pole emploi|randodate|celibataires|\btest\b|bibliotheque|mediatheque|ludotheque|"
                 r"archives|universite|lycee|college|ecole|scolaire|rectorat|creche|ehpad|mairie de quartier|"
                 r"conseil (municipal|departemental|regional)|vie associative|tableau de bord")

# Mots-clés de l'agenda (sans accents) → genre. Le nom de l'événement passe d'abord (règles communes du robot).
PAR_MOTS_CLES = [
    ('concert', r"\b(concerts?|musique|musiques actuelles|live|rap|hip[- ]hop|rock|punk|metal|jazz|blues|soul|funk|"
                r"electro|techno|house|reggae|chanson|pop|folk|classique|opera|recital|orchestre|dj)\b"),
    ('spectacle', r"\b(spectacles?|theatre|humour|stand[- ]?up|one man show|danse|ballet|cirque|magie|comedie|"
                  r"marionnettes?|cabaret|impro(visation)?)\b"),
    ('fete', r"\b(soirees?|clubbing|club|fete|bal|guinguette|nuit|carnaval|festivites?)\b"),
    ('marche', r"\b(marches?|brocantes?|vide[- ]greniers?|puces|braderie|marche de noel)\b"),
    ('degustation', r"\b(degustations?|oenologie|vins?|bieres?)\b"),
    ('expo', r"\b(expositions?|expo|vernissage|photographie|art contemporain|peinture|sculpture)\b"),
]

# Pas une sortie, même publié par une salle : forums emploi, salons des métiers, réunions d'information…
PAS_UNE_SORTIE_OA = r"\b(metiers?|emploi|recrutement|job ?dating|forum|salon de l.etudiant|orientation|reunion d.information|webinaire|permanence|benevol\w*)\b"
# Public jeune, dit dans les mots-clés ou la description (le nom ne le dit pas toujours : « Griff et les Fabuloptères »).
JEUNE_PUBLIC = r"\b(jeune public|tout public des \d|des \d ans|a partir de [1-9] ans|scolaires?|enfants?|famille|petite enfance|creche|maternelle)\b"

# OpenAgenda : 1 programmé, 2 reprogrammé, 3 en ligne, 4 reporté, 5 complet, 6 annulé.
STATUTS_GARDES = {1, 2, 5}
SUR_PLACE = 1


def identifiant(valeur):
    """Les champs « status » / « attendancemode » arrivent en objet ou en texte JSON : {'id': 1, …} → 1."""
    if isinstance(valeur, str):
        try:
            valeur = json.loads(valeur)
        except ValueError:
            return None
    if isinstance(valeur, dict):
        valeur = valeur.get('id')
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def liste(valeur):
    if isinstance(valeur, str):
        try:
            valeur = json.loads(valeur)
        except ValueError:
            return [valeur]
    return valeur if isinstance(valeur, list) else []


def genre_par_mots_cles(mots, sans_accents):
    """Le genre le plus cité par les mots-clés (à égalité, l'ordre de PAR_MOTS_CLES) : « Théâtre, musique » = spectacle."""
    texte = sans_accents(' '.join(m for m in mots if isinstance(m, str)))
    meilleur, score = None, 0
    for g, motif in PAR_MOTS_CLES:
        n = len(re.findall(motif, texte))
        if g == 'spectacle':
            n *= 2  # « théâtre » ou « danse » dit plus que « musique », souvent là pour la bande-son
        if n > score:
            meilleur, score = g, n
    return meilleur


def jours_et_heures(timings, debut, fin):
    """[{'begin': '2026-12-12T20:00:00+01:00', …}, …] → {jour: 'HH:MM'} (1re séance du jour, heure de France)."""
    jours = {}
    for t in liste(timings):
        m = re.match(r'(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})', (t or {}).get('begin') or '') if isinstance(t, dict) else None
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


def lire(chemin, debut, fin, genre_par_nom, nettoyer, sans_accents, duree_max, periodes_depuis, pas_une_sortie, pas_une_salle, deps=None):
    """Événements OpenAgenda au format des tuiles."""
    with open(chemin, encoding='utf-8') as f:
        fiches = json.load(f)
    if isinstance(fiches, dict):
        fiches = fiches.get('results') or []
    evenements, vus, compte, ecartes = [], set(), collections.Counter(), collections.Counter()
    for fiche in fiches:
        if not isinstance(fiche, dict):
            continue
        nom = nettoyer(re.sub(r'<[^>]+>', ' ', fiche.get('title_fr') or ''), 100)
        position = fiche.get('location_coordinates') or {}
        try:
            lat, lon = float(position['lat']), float(position['lon'])
        except (KeyError, TypeError, ValueError):
            ecartes['sans position'] += 1
            continue
        if not nom or not (41 <= lat <= 51.5 and -5.5 <= lon <= 10):
            ecartes['hors de France'] += 1
            continue
        if identifiant(fiche.get('status')) not in STATUTS_GARDES or identifiant(fiche.get('attendancemode')) not in (None, SUR_PLACE):
            ecartes['annulé, reporté ou en ligne'] += 1
            continue
        if re.search(AGENDA_ECARTE, sans_accents(fiche.get('originagenda_title') or '')):
            ecartes['agenda écarté'] += 1
            continue
        age_max = fiche.get('age_max')
        if isinstance(age_max, (int, float)) and 0 < age_max <= 14:
            ecartes['enfants'] += 1
            continue
        salle = nettoyer(fiche.get('location_name'), 60)
        adresse = nettoyer(fiche.get('location_address'), 120)
        par_nom = genre_par_nom(nom)
        if par_nom is None or re.search(pas_une_sortie, sans_accents(nom)) or re.search(pas_une_salle, sans_accents(salle)):
            ecartes['pas une sortie'] += 1
            continue
        if not salle and not adresse:
            ecartes['sans adresse'] += 1
            continue
        cp = str(fiche.get('location_postalcode') or '').strip()
        if deps is not None and cp and not deps.coherent(cp, lat, lon):
            ecartes['position hors du département'] += 1
            continue
        mots = [m for m in liste(fiche.get('keywords_fr')) if isinstance(m, str)]
        if re.search(PAS_UNE_SORTIE_OA, sans_accents(' '.join([nom, *mots]))) or re.search(pas_une_sortie, sans_accents(' '.join(mots))):
            ecartes['pas une sortie'] += 1
            continue
        if re.search(JEUNE_PUBLIC, sans_accents(' '.join([*mots, fiche.get('description_fr') or '']))):
            ecartes['enfants'] += 1
            continue
        # Le nom d'abord (« Happy Apocalypse | Théâtre »), puis les mots-clés, puis la description.
        g = par_nom or genre_par_mots_cles([nom], sans_accents) or genre_par_mots_cles(mots, sans_accents) \
            or genre_par_mots_cles([fiche.get('description_fr') or ''], sans_accents)
        if not g:
            ecartes['genre inconnu'] += 1
            continue
        jours = jours_et_heures(fiche.get('timings'), debut, fin)
        periodes = [p for p in periodes_depuis(jours)
                    if (dt.date.fromisoformat(p[1]) - dt.date.fromisoformat(p[0])).days <= duree_max]
        if not periodes:
            ecartes['hors des dates ou permanent'] += 1
            continue
        gardes = {j: h for j, h in jours.items() if any(p[0] <= j <= p[1] for p in periodes)}
        if g == 'expo' and len(gardes) > duree_max:
            ecartes['hors des dates ou permanent'] += 1
            continue
        cle = (sans_accents(nom), round(lat, 3), round(lon, 3), periodes[0][0])
        if cle in vus:
            continue
        vus.add(cle)
        heure = collections.Counter(gardes.values()).most_common(1)[0][0]
        autres = {j: h for j, h in gardes.items() if h != heure and h != '00:00'}
        resume = nettoyer(re.sub(r'<[^>]+>', ' ', fiche.get('description_fr') or ''), 150)
        entete = salle if salle and sans_accents(salle) not in sans_accents(nom) else ''
        evenement = {
            'id': f"oa-{str(fiche.get('uid') or '')[:30] or f'{lat:.4f},{lon:.4f}'}",
            'nom': nom,
            'genre': g,
            'lat': round(lat, 5),
            'lon': round(lon, 5),
            'commune': nettoyer(fiche.get('location_city'), 60),
            'adresse': nettoyer(', '.join(x for x in [salle, adresse] if x and not (salle and x == adresse and x == salle)), 120),
            'periodes': periodes,
            'description': nettoyer('. '.join(x for x in [entete, resume] if x), 240),
        }
        if heure != '00:00':
            evenement['heure'] = heure
        if autres:
            evenement['heures'] = autres
        if re.search(r"\b(gratuit|entree libre|acces libre)\b", sans_accents(fiche.get('conditions_fr') or '')):
            evenement['gratuit'] = True
        lien = fiche.get('canonicalurl') or ''
        if re.match(r'https://[^\s<>]+$', lien):
            evenement['lien'] = lien
        evenements.append(evenement)
        compte[g] += 1
    return evenements, dict(compte), dict(ecartes)

"""Liste d'entreprises à contacter pour l'espace pro de Tikette (lancement manuel, workflow prospects.yml).

Lit les fichiers DATAtourisme (place + product, licence ouverte Etalab 2.0), garde les activités
privées et réservables (pas les musées municipaux, parcs, sites naturels…) dans les départements
choisis et écrit un CSV : nom, activité, commune, code postal, e-mail, téléphone, site, adresse.
Le fichier est seulement envoyé comme « artefact » du workflow (gardé 1 jour), jamais publié dans le dépôt.

Usage : python3 outils/prospects.py sortie.csv "30,84,13,34" place.csv [product.csv …]
Avec TYPES=tout : les deux à la fois. Avec TYPES=sorties dans l'environnement : restos, bars, boîtes de nuit, salles de concert et de spectacle à la place
des activités (demande de Greg, 6 déc. 2026).
"""
import collections
import os
import csv
import re
import sys

sys.path.insert(0, 'outils')
from datatourisme import genre, nettoyer, premier_lien, sans_accents  # noqa: E402

ACTIVITES = {
    'vr': 'Réalité virtuelle', 'hache': 'Lancer de hache', 'tir': 'Stand de tir', 'soufflerie': 'Chute libre indoor',
    'velorail': 'Vélorail', 'usine': "Visite d'atelier / savoir-faire", 'insolite': 'Activité insolite', 'tir_arc': "Tir à l'arc",
    'labyrinthe': 'Labyrinthe', 'cabaret': 'Cabaret / dîner-spectacle', 'billard': 'Billard / bar à jeux',
    'brasserie': 'Brasserie / distillerie', 'grotte': 'Grotte', 'observatoire': 'Observatoire', 'ferme': 'Ferme / cueillette',
    'aerien': 'Montgolfière / parapente / ULM', 'eaux_vives': 'Rafting / canyoning', 'canoe': 'Canoë / kayak / paddle',
    'voile': 'Voile / plongée / nautique', 'bateau': 'Bateau / croisière', 'climbing_adventure': 'Accrobranche / via ferrata',
    'climbing': 'Escalade', 'escape': 'Escape game', 'laser_tag': 'Laser game', 'paintball': 'Paintball', 'karting': 'Karting',
    'bowling_alley': 'Bowling', 'ice_rink': 'Patinoire', 'trampoline_park': 'Trampoline', 'miniature_golf': 'Mini-golf',
    'golf': 'Golf', 'horse_riding': 'Équitation', 'velo': 'Location de vélos', 'theme_park': "Parc d'attractions",
    'water_park': 'Parc aquatique', 'zoo': 'Parc animalier', 'aquarium': 'Aquarium', 'planetarium': 'Planétarium',
    'bains': 'Spa / bien-être', 'atelier': 'Atelier / cours', 'winery': 'Domaine / dégustation',
}
# Restos, bars, sorties du soir : d'abord le nom, puis la catégorie DATAtourisme.
SORTIES_MOTS = [
    ('Boîte de nuit', r"\b(discotheque|boite de nuit|night ?club|club de nuit)\b"),
    ('Salle de concert', r"\b(salle de concert|cafe[- ]concert|smac|zenith|scene de musiques? actuelles|jazz club|club de jazz|live music|musiques actuelles)\b"),
    ('Théâtre / salle de spectacle', r"\b(theatre|comedy club|cafe[- ]theatre|salle de spectacles?|opera|music[- ]hall|comedie)\b"),
    ('Bar / pub', r"\b(bar|pub|cocktails?|bar a vins?|tapas|brewpub|guinguette|rooftop|speakeasy)\b"),
    ('Restaurant', r"\b(restaurant|bistrot?|brasserie|pizzeria|creperie|auberge|table d.hotes?|trattoria|sushi|grill|rotisserie|estaminet)\b"),
]
SORTIES_CATS = [
    ('Boîte de nuit', r'night|disco'),
    ('Salle de concert', r'concert|music'),
    ('Théâtre / salle de spectacle', r'theat|showroom|performance|spectacle|entertainmentandevent'),
    ('Bar / pub', r'barorpub|\bbar|pub\b|cafe|teahouse|winebar'),
    ('Restaurant', r'restaurant|food|bistro|brasserie|pizz|creperie|cuisine|gourmet'),
]
SORTIES_EXCLURE = re.compile(r'\b(hotel|camping|chambres? d.hotes?|gite|residence|ecole|college|lycee|mairie|eglise|cinema|piscine|stade|gymnase|salle des fetes|salle polyvalente|foyer|cantine|self|traiteur|boulangerie|epicerie|supermarche|station[- ]service)\b')
COMPTE_CATS = collections.Counter()


def genre_sortie(nom, categories):
    texte = sans_accents(nom)
    if SORTIES_EXCLURE.search(texte):
        return None
    cats = [c.split('#')[-1] for c in (categories or '').split('|') if c.startswith('https://www.datatourisme.fr/ontology/core#')]
    if {'Accommodation', 'HotelTrade', 'CampingAndCaravanning', 'ReligiousSite'} & set(cats):
        return None
    for g, motif in SORTIES_MOTS:
        if re.search(motif, texte):
            return g
    bas = ' '.join(cats).lower()
    for g, motif in SORTIES_CATS:
        if re.search(motif, bas):
            return g
    return None


EXEMPLES = []
MAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
TEL = re.compile(r'(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}')


def main():
    sortie, deps = sys.argv[1], [d.strip() for d in sys.argv[2].split(',')]
    lignes, vus = [], set()
    global EXEMPLES
    csv.field_size_limit(10**9)
    for chemin in sys.argv[3:]:
        with open(chemin, encoding='utf-8', newline='') as f:
            for l in csv.DictReader(f):
                cp, _, commune = (l.get('Code_postal_et_commune') or '').partition('#')
                cp = cp.strip()
                if not any(cp.startswith(d) for d in deps):
                    continue
                nom = nettoyer(l.get('Nom_du_POI'), 90)
                mode = os.environ.get('TYPES') or ''
                if mode == 'tout':
                    g = genre(nom, l.get('Categories_de_POI')) if len(nom) >= 3 else None
                    act = ACTIVITES.get(g) or (genre_sortie(nom, l.get('Categories_de_POI')) if len(nom) >= 3 else None)
                    if not act:
                        continue
                elif mode == 'sorties':
                    # Ce qui est déjà une activité (domaine, spa, bowling…) reste dans l'autre liste.
                    if len(nom) >= 3 and genre(nom, l.get('Categories_de_POI')) in ACTIVITES:
                        continue
                    for c in (l.get('Categories_de_POI') or '').split('|'):
                        COMPTE_CATS[c.split('#')[-1]] += 1
                    act = genre_sortie(nom, l.get('Categories_de_POI')) if len(nom) >= 3 else None
                    if not act:
                        continue
                else:
                    g = genre(nom, l.get('Categories_de_POI')) if len(nom) >= 3 else None
                    if g not in ACTIVITES:
                        continue
                    act = ACTIVITES[g]
                contacts = l.get('Contacts_du_POI') or ''
                if len(EXEMPLES) < 6 and contacts:
                    EXEMPLES.append(contacts[:300])
                mails = sorted({m.lower().rstrip('.') for m in MAIL.findall(contacts)})
                tels = sorted({re.sub(r'[\s.-]', '', t) for t in TEL.findall(contacts)})
                site = premier_lien(contacts) or ''
                if not (mails or tels or site):
                    continue
                cle = (sans_accents(nom), cp)
                if cle in vus:
                    continue
                vus.add(cle)
                lignes.append({
                    'Département': cp[:2], 'Commune': nettoyer(commune, 50), 'Code postal': cp, 'Nom': nom,
                    'Activité': act, 'E-mail': ' / '.join(mails[:2]), 'Téléphone': ' / '.join(tels[:2]),
                    'Site': site, 'Adresse': nettoyer((l.get('Adresse_postale') or '').split('#')[0], 100),
                })
    lignes.sort(key=lambda x: (x['Département'], x['Activité'], x['Commune'], x['Nom']))
    with open(sortie, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0].keys()), delimiter=';')
        w.writeheader()
        w.writerows(lignes)
    par = {}
    for x in lignes:
        par[x['Activité']] = par.get(x['Activité'], 0) + 1
    print(len(lignes), 'entreprises,', sum(1 for x in lignes if x['E-mail']), 'avec e-mail')
    print(sorted(par.items(), key=lambda kv: -kv[1]))
    if COMPTE_CATS:
        print('Catégories vues :', COMPTE_CATS.most_common(120))


if __name__ == '__main__':
    main()

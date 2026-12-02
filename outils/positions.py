"""Garde-fous sur la commune et la position des fiches DATAtourisme (2 déc. 2026).

Deux défauts vus sur de vraies fiches autour de Paris :
- le champ « Code_postal_et_commune » contient parfois plusieurs communes (« 95610#Éragny|95610#Éragny-sur-Oise ») ;
- la position est parfois celle d'un autre endroit : le « Marché de Noël de Flers » (Orne, 61100) posé au
  marché Saint-Germain à Paris, un poney-club de Haute-Saône posé au point zéro de Paris.

Pour le second, pas de carte des départements : on calcule le milieu de chaque département d'après ses propres
fiches (médiane des positions, par code postal), puis on écarte une fiche posée bien plus loin de ce milieu que
les autres fiches du même département.
"""
import csv
import math

MIN_FICHES = 30       # en dessous, on ne sait pas où est le département : pas de contrôle
SEUIL_MIN_KM = 30     # un petit département (Paris) garde de la marge


def commune_et_code(champ):
    """« 95610#Éragny|95610#Éragny-sur-Oise » → ('95610', 'Éragny'). Champ vide → ('', '')."""
    premier = (champ or '').split('|')[0]
    cp, _, commune = premier.partition('#')
    cp = cp.strip()
    return (cp if cp.isdigit() and len(cp) == 5 else ''), commune.strip()


def departement(cp):
    if not cp:
        return ''
    return cp[:3] if cp[:2] in ('97', '98') else cp[:2]


def distance_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def _mediane(valeurs):
    v = sorted(valeurs)
    return v[len(v) // 2]


class Departements:
    """Milieu et étendue de chaque département, d'après les fiches elles-mêmes."""

    def __init__(self):
        self._points = {}
        self._reperes = None
        self.ecartes = 0

    def ajouter(self, cp, lat, lon):
        d = departement(cp)
        if d:
            self._points.setdefault(d, []).append((lat, lon))
            self._reperes = None

    def lire_csv(self, chemin):
        csv.field_size_limit(10**9)
        with open(chemin, encoding='utf-8', newline='') as f:
            for ligne in csv.DictReader(f):
                try:
                    lat, lon = float(ligne['Latitude']), float(ligne['Longitude'])
                except (KeyError, ValueError, TypeError):
                    continue
                cp, _ = commune_et_code(ligne.get('Code_postal_et_commune'))
                self.ajouter(cp, lat, lon)
        return self

    def _calculer(self):
        self._reperes = {}
        for d, points in self._points.items():
            if len(points) < MIN_FICHES:
                continue
            lat, lon = _mediane(p[0] for p in points), _mediane(p[1] for p in points)
            distances = sorted(distance_km(lat, lon, a, b) for a, b in points)
            p95 = distances[int(len(distances) * 0.95)]
            self._reperes[d] = (lat, lon, max(SEUIL_MIN_KM, 1.4 * p95 + 10))

    def coherent(self, cp, lat, lon):
        """Faux seulement quand on est sûr : code postal connu, département assez fourni, position bien trop loin."""
        if self._reperes is None:
            self._calculer()
        repere = self._reperes.get(departement(cp))
        if not repere:
            return True
        if distance_km(repere[0], repere[1], lat, lon) <= repere[2]:
            return True
        self.ecartes += 1
        return False

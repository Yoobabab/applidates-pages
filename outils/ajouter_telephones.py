"""Ajoute aux tuiles publiées les numéros trouvés sur les sites des lieux (outils/telephones_sites.py).

Usage : python3 outils/ajouter_telephones.py <dossier lieux/v1> <cache.json>
Ne remplace jamais un numéro déjà connu (OpenStreetMap, offices de tourisme).
"""
import json
import math
import os
import re
import sys
import unicodedata

MOTS_VIDES = {'le', 'la', 'les', 'l', 'de', 'du', 'des', 'd', 'et', 'au', 'aux', 'a', 'en', 'sur'}
DISTANCE_MAX_M = 300


def cle_nom(nom):
    s = unicodedata.normalize('NFD', (nom or '').lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    mots = [m for m in re.split(r'[^a-z0-9]+', s) if m and m not in MOTS_VIDES]
    return ' '.join(mots)


def meme_nom(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    court, long_ = sorted((a, b), key=len)
    return len(court) >= 8 and (' ' + court + ' ') in (' ' + long_ + ' ')


def distance_m(la1, lo1, la2, lo2):
    x = math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2))
    y = math.radians(la2 - la1)
    return 6371000 * math.hypot(x, y)


def croiser(dossier):
    """Le même lieu dans OpenStreetMap et chez un office de tourisme (même nom, < 300 m) :
    chacun prend le numéro et le site de l'autre s'il lui manque."""
    osm, fichiers = {}, {}
    for sous in ('s', 't', 'r'):
        chemin = os.path.join(dossier, sous)
        if not os.path.isdir(chemin):
            continue
        for f in os.listdir(chemin):
            fichier = os.path.join(chemin, f)
            try:
                liste = json.load(open(fichier))
            except Exception:
                continue
            fichiers[fichier] = [liste, False]
            for e in liste if isinstance(liste, list) else []:
                if isinstance(e, list) and len(e) > 3 and isinstance(e[3], dict) and e[3].get('n'):
                    cle = (int(math.floor(e[1] * 10)), int(math.floor(e[2] * 10)))
                    osm.setdefault(cle, []).append((cle_nom(e[3]['n']), e[1], e[2], e[3], fichier))
    chemin = os.path.join(dossier, 'dt')
    vers_dt = vers_osm = 0
    if os.path.isdir(chemin):
        for f in os.listdir(chemin):
            fichier = os.path.join(chemin, f)
            try:
                liste = json.load(open(fichier))
            except Exception:
                continue
            change = False
            for lieu in liste if isinstance(liste, list) else []:
                if not isinstance(lieu, dict):
                    continue
                nom = cle_nom(lieu.get('n'))
                la, lo = lieu.get('la'), lieu.get('lo')
                if not nom or la is None or lo is None:
                    continue
                i, j = int(math.floor(la * 10)), int(math.floor(lo * 10))
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        for n2, la2, lo2, t, f2 in osm.get((i + di, j + dj), []):
                            if not meme_nom(nom, n2) or distance_m(la, lo, la2, lo2) > DISTANCE_MAX_M:
                                continue
                            for cle in ('ph', 'w'):
                                if not lieu.get(cle) and t.get(cle):
                                    lieu[cle] = t[cle]; change = True
                                    vers_dt += cle == 'ph'
                                elif not t.get(cle) and lieu.get(cle):
                                    t[cle] = lieu[cle]; fichiers[f2][1] = True
                                    vers_osm += cle == 'ph'
            if change:
                json.dump(liste, open(fichier, 'w'), ensure_ascii=False, separators=(',', ':'))
    for fichier, (liste, change) in fichiers.items():
        if change:
            json.dump(liste, open(fichier, 'w'), ensure_ascii=False, separators=(',', ':'))
    print(f'Même lieu des deux côtés : {vers_dt} numéros donnés aux offices de tourisme, {vers_osm} à OpenStreetMap')


ETRANGERS = ('.ch', '.be', '.lu', '.mc')
PARTAGE_MAX = 5  # un même numéro sur plus de 5 sites différents : standard d'une chaîne ou d'un prestataire, pas le lieu


def numeros_fiables(cache):
    """Numéros lus sur les sites, sans ceux qu'on ne peut pas croire :
    - un numéro trouvé sur plus de 5 sites (agence web, standard d'une chaîne…) ;
    - un numéro « à la française » lu sur un site suisse, belge, luxembourgeois ou monégasque (mal découpé)."""
    numeros = {s: v['p'] for s, v in cache.items() if v.get('p')}
    compte = {}
    for p in numeros.values():
        compte[p] = compte.get(p, 0) + 1
    douteux = {p for p, n in compte.items() if n > PARTAGE_MAX}
    bons = {}
    for site, p in numeros.items():
        hote = re.sub(r'^https?://', '', site.lower()).split('/')[0].split(':')[0]
        if p in douteux or (hote.endswith(ETRANGERS) and p.startswith('0')):
            continue
        bons[site] = p
    return bons, douteux


def main():
    dossier, chemin_cache = sys.argv[1], sys.argv[2]
    cache = json.load(open(chemin_cache)) if os.path.exists(chemin_cache) else {}
    numeros, douteux = numeros_fiables(cache)
    lus = {s: v['p'] for s, v in cache.items() if v.get('p')}
    ajoutes = retires = 0
    for sous in ('s', 'dt', 'r', 't'):
        chemin = os.path.join(dossier, sous)
        if not os.path.isdir(chemin):
            continue
        for f in os.listdir(chemin):
            fichier = os.path.join(chemin, f)
            try:
                liste = json.load(open(fichier))
            except Exception:
                continue
            change = False
            for e in liste if isinstance(liste, list) else []:
                t = e[3] if isinstance(e, list) and len(e) > 3 else e
                if not isinstance(t, dict):
                    continue
                w = t.get('w')
                # Un numéro venu du site (marqué « pw », ou égal à celui lu sur le site) qui n'est plus jugé fiable : retiré.
                if t.get('ph') and (t.get('pw') or (w and lus.get(w) == t['ph'])) and numeros.get(w) != t['ph']:
                    del t['ph']
                    t.pop('pw', None)
                    change = True
                    retires += 1
                if not t.get('ph') and numeros.get(w):
                    t['ph'] = numeros[w]
                    t['pw'] = 1
                    change = True
                    ajoutes += 1
            if change:
                json.dump(liste, open(fichier, 'w'), ensure_ascii=False, separators=(',', ':'))
    print(f'{ajoutes} numéros ajoutés aux lieux, {retires} retirés ({len(numeros)} sites avec un numéro fiable, '
          f'{len(douteux)} numéros partagés par trop de sites écartés)')
    croiser(dossier)


if __name__ == '__main__':
    main()

"""Ajoute aux tuiles publiées les numéros trouvés sur les sites des lieux (outils/telephones_sites.py).

Usage : python3 outils/ajouter_telephones.py <dossier lieux/v1> <cache.json>
Ne remplace jamais un numéro déjà connu (OpenStreetMap, offices de tourisme).
"""
import json
import os
import sys


def main():
    dossier, chemin_cache = sys.argv[1], sys.argv[2]
    cache = json.load(open(chemin_cache))
    numeros = {s: v['p'] for s, v in cache.items() if v.get('p')}
    ajoutes = 0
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
                if isinstance(t, dict) and not t.get('ph') and numeros.get(t.get('w')):
                    t['ph'] = numeros[t['w']]
                    change = True
                    ajoutes += 1
            if change:
                json.dump(liste, open(fichier, 'w'), ensure_ascii=False, separators=(',', ':'))
    print(f'{ajoutes} numéros ajoutés aux lieux ({len(numeros)} sites avec numéro dans le cache)')


if __name__ == '__main__':
    main()

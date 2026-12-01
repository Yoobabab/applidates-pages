"""Vérifie que les domaines des adresses e-mail peuvent recevoir du courrier (enregistrement MX, sinon A).

Usage : python3 outils/verifier_mx.py domaines.txt sortie.csv
Sortie : domaine;etat;detail  (etat = ok, sans_mx, inexistant, erreur). Seuls les domaines sont lus, jamais les adresses.
"""
import concurrent.futures as cf
import csv
import sys

import dns.resolver

R = dns.resolver.Resolver()
R.lifetime = 8


def verifier(d):
    try:
        mx = R.resolve(d, 'MX')
        hotes = sorted(str(x.exchange).rstrip('.') for x in mx)
        if hotes == [''] or hotes == ['.']:
            return d, 'sans_mx', 'refuse le courrier (MX nul)'
        return d, 'ok', ' '.join(hotes[:2])
    except dns.resolver.NXDOMAIN:
        return d, 'inexistant', 'le domaine n’existe pas'
    except dns.resolver.NoAnswer:
        try:
            R.resolve(d, 'A')
            return d, 'ok', 'pas de MX, A seulement'
        except Exception:
            return d, 'sans_mx', 'ni MX ni A'
    except Exception as e:
        return d, 'erreur', type(e).__name__


def main():
    doms = sorted({l.strip().lower() for l in open(sys.argv[1], encoding='utf-8') if '.' in l})
    with cf.ThreadPoolExecutor(32) as ex:
        res = list(ex.map(verifier, doms))
    # 2e essai pour les erreurs passagères
    res = [verifier(d) if e == 'erreur' else (d, e, x) for d, e, x in res]
    with open(sys.argv[2], 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(['domaine', 'etat', 'detail'])
        w.writerows(res)
    print(len(res), 'domaines :', {k: sum(1 for r in res if r[1] == k) for k in ('ok', 'sans_mx', 'inexistant', 'erreur')})


if __name__ == '__main__':
    main()

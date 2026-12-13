"""Numéros de téléphone lus sur le site des lieux qui n'en ont pas (demande de Greg, 13 déc. 2026 :
une activité à réserver n'est proposée que si on peut appeler).

Usage : python3 outils/telephones_sites.py <dossier lieux/v1> <cache.json> <minutes max>

- Lit les tuiles publiées (s, dt d'abord : activités ; puis r, t : restos et bars) et garde les lieux
  qui ont un site (« w ») mais pas de numéro (« ph »).
- Ouvre la page d'accueil du site (puis jusqu’à 5 pages contact / mentions / accès…, liées ou devinées), en respectant robots.txt.
- Garde un numéro seulement s'il est clair : un lien « tel: » ou un numéro écrit, au plus 3 numéros
  différents sur la page (au-delà, c'est un annuaire ou une chaîne : on ne devine pas).
- Le cache (site -> numéro, date) évite de refaire les sites déjà lus ; un site sans numéro est retenté
  après 60 jours.
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import urllib.robotparser

AGENT = 'TiketteBot/1.0 (+https://tikette.fr)'
DELAI = 8
TAILLE_MAX = 500_000
FILS = 64
REESSAI_JOURS = 60
# Sites qui ne donnent jamais le numéro du lieu lui-même.
HOTES_EXCLUS = ('facebook.com', 'instagram.com', 'tripadvisor', 'google.', 'goo.gl', 'linktr.ee',
                'youtube.com', 'twitter.com', 'x.com', 'tiktok.com', 'pagesjaunes.fr', 'yelp.')

TEL_LIEN = re.compile(r'href=["\']tel:([^"\']+)["\']', re.I)
# Numéro français écrit : 04 90 12 34 56, 04.90.12.34.56, 0490123456, +33 4 90 12 34 56, +33 (0)4…
TEL_TEXTE = re.compile(r'(?<![\d+])(?:\+33\s?\(?0?\)?\s?|0)([1-79](?:[\s.\-]?\d{2}){4})(?!\d)')
# Pages où un lieu met son numéro quand l'accueil n'en a pas.
LIEN_CONTACT = re.compile(r'href=["\']([^"\'#]*(?:contact|mentions|legal|acces|nous-trouver|infos-pratiques|reserv|coordonn|joindre|ou-nous|plan|horaires|informations|a-propos|about|qui-sommes)[^"\'#]*)["\']', re.I)
# Données structurées (schema.org) : « "telephone": "+33 4 90…" », itemprop="telephone".
TEL_SCHEMA = re.compile(r'"telephone"\s*:\s*"([^"]{6,30})"|itemprop=["\']telephone["\'][^>]*?(?:content=["\']([^"\']+)["\'])?[^>]*>([^<]{6,30})?', re.I)
# Dans les scripts (sites Wix, Squarespace… qui mettent le texte en JSON) : seulement un numéro bien écrit
# avec des séparateurs (« 04 90 12 34 56 », « 04.90… »), jamais une suite de chiffres collés.
TEL_SCRIPT = re.compile(r'(?<![\d+])(?:\+33\s?\(?0?\)?\s?|0)([1-79](?:[ .\u00a0]\d{2}){4})(?!\d)')
# Pages essayées même sans lien vers elles.
PAGES_DEVINEES = ('/contact', '/contact/', '/nous-contacter', '/contact.html', '/mentions-legales')
PAGES_MAX = 5
VERSION = 3  # version de la lecture : un site lu sans numéro par une version plus ancienne est relu


def normaliser(brut):
    """« +33 (0)4 90-12.34.56 » -> « 04 90 12 34 56 » ; numéro étranger -> « +32 9 123 45 67 » tel quel nettoyé."""
    s = re.sub(r'[^\d+]', '', brut.replace('(0)', ''))
    if s.startswith('0033'):
        s = '+33' + s[4:]
    if s.startswith('+33'):
        s = '0' + s[3:]
    if re.fullmatch(r'0[1-9]\d{8}', s):
        if s.startswith('089'):  # numéros surtaxés : jamais
            return None
        return ' '.join([s[:2]] + [s[i:i + 2] for i in range(2, 10, 2)])
    if re.fullmatch(r'\+(32|41|352|377)\d{7,11}', s):  # Belgique, Suisse, Luxembourg, Monaco
        return s
    return None


def numeros(html, etranger=False):
    """Numéros clairs d'une page : les liens tel: d'abord, sinon les numéros écrits (français seulement :
    sur un site suisse, belge… un numéro écrit serait mal découpé)."""
    liens = [n for n in (normaliser(urllib.parse.unquote(x)) for x in TEL_LIEN.findall(html)) if n]
    for m in TEL_SCHEMA.finditer(html):
        brut = next((g for g in m.groups() if g), '')
        n = normaliser(brut) if brut else None
        if n:
            liens.append(n)
    if etranger:  # site étranger : seulement les numéros internationaux (+41…, +32…)
        return [n for n in liens if n.startswith('+')]
    if liens:
        return liens
    texte = re.sub(r'<script.*?</script>|<style.*?</style>', ' ', html, flags=re.S | re.I)
    texte = re.sub(r'<[^>]+>', ' ', texte)
    ecrits = [n for n in (normaliser('0' + m) for m in TEL_TEXTE.findall(texte)) if n]
    if ecrits:
        return ecrits
    scripts = ' '.join(re.findall(r'<script.*?</script>', html, flags=re.S | re.I)).replace('\\u00a0', ' ')
    vus = {n for n in (normaliser('0' + m) for m in TEL_SCRIPT.findall(scripts)) if n}
    return list(vus) if len(vus) == 1 else []


def choisir(liste):
    """Le numéro le plus présent, seulement s'il y a au plus 3 numéros différents."""
    if not liste:
        return ''
    compte = {}
    for n in liste:
        compte[n] = compte.get(n, 0) + 1
    if len(compte) > 3:
        return ''
    return max(compte.items(), key=lambda x: (x[1], -liste.index(x[0])))[0]


_robots = {}


def autorise(url):
    p = urllib.parse.urlsplit(url)
    base = f'{p.scheme}://{p.netloc}'
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + '/robots.txt', headers={'User-Agent': AGENT})
            with urllib.request.urlopen(req, timeout=DELAI) as r:
                rp.parse(r.read(100_000).decode('utf-8', 'ignore').splitlines())
        except Exception:
            rp = None  # pas de robots.txt lisible : on lit la page
        _robots[base] = rp
    rp = _robots[base]
    return rp is None or rp.can_fetch(AGENT, url)


def lire(url):
    req = urllib.request.Request(url, headers={'User-Agent': AGENT, 'Accept': 'text/html'})
    with urllib.request.urlopen(req, timeout=DELAI) as r:
        if 'html' not in (r.headers.get('Content-Type') or 'text/html'):
            return '', r.geturl()
        return r.read(TAILLE_MAX).decode(r.headers.get_content_charset() or 'utf-8', 'ignore'), r.geturl()


def ouvrir(url):
    """Page d'accueil ; un site au certificat cassé ou sans https est relu en http (jamais sans vérifier)."""
    try:
        return lire(url)
    except Exception:
        if url.startswith('https://'):
            return lire('http://' + url[8:])
        raise


def telephone_du_site(site):
    url = site if '://' in site else 'https://' + site
    if any(h in urllib.parse.urlsplit(url).netloc.lower() for h in HOTES_EXCLUS):
        return ''
    if not autorise(url):
        return ''
    html, finale = ouvrir(url)
    etranger = urllib.parse.urlsplit(finale).netloc.lower().endswith(('.ch', '.be', '.lu', '.mc'))
    n = choisir(numeros(html, etranger))
    if n:
        return n
    hote = urllib.parse.urlsplit(finale).netloc
    racine = f'{urllib.parse.urlsplit(finale).scheme}://{hote}'
    pages = [urllib.parse.urljoin(finale, m.group(1)) for m in LIEN_CONTACT.finditer(html)]
    pages += [racine + d for d in PAGES_DEVINEES]
    essayes = set()
    for page in pages:
        page = page.split('#')[0]
        if (page in essayes or urllib.parse.urlsplit(page).netloc != hote
                or re.search(r'\.(pdf|jpe?g|png|gif|webp|zip|docx?)$', page, re.I)):
            continue
        essayes.add(page)
        if len(essayes) > PAGES_MAX:
            break
        if autorise(page):
            try:
                n = choisir(numeros(lire(page)[0], etranger))
            except Exception:
                continue
            if n:
                return n
    return ''


def sites_sans_numero(dossier):
    """Sites des lieux sans numéro, activités d'abord."""
    vus, ordre = set(), []
    for sous in ('s', 'dt', 'r', 't'):
        chemin = os.path.join(dossier, sous)
        if not os.path.isdir(chemin):
            continue
        for f in sorted(os.listdir(chemin)):
            try:
                liste = json.load(open(os.path.join(chemin, f)))
            except Exception:
                continue
            for e in liste if isinstance(liste, list) else []:
                t = e[3] if isinstance(e, list) and len(e) > 3 else e
                if isinstance(t, dict) and t.get('w') and not t.get('ph') and t['w'] not in vus:
                    vus.add(t['w'])
                    ordre.append(t['w'])
    return ordre


def main():
    dossier, chemin_cache, minutes = sys.argv[1], sys.argv[2], float(sys.argv[3])
    fin = time.time() + minutes * 60
    cache = json.load(open(chemin_cache)) if os.path.exists(chemin_cache) else {}
    aujourdhui = dt.date.today()
    limite = (aujourdhui - dt.timedelta(days=REESSAI_JOURS)).isoformat()
    a_faire = [s for s in sites_sans_numero(dossier)
               if s not in cache or (not cache[s]['p'] and (cache[s]['d'] < limite or cache[s].get('v', 1) < VERSION))]
    print(f'{len(a_faire)} sites à lire ({len(cache)} déjà en cache)', flush=True)
    trouves = lus = 0
    with cf.ThreadPoolExecutor(FILS) as pool:
        en_cours = {}
        it = iter(a_faire)
        def lancer():
            for s in it:
                if time.time() > fin:
                    return
                en_cours[pool.submit(telephone_du_site, s)] = s
                if len(en_cours) >= FILS * 2:
                    return
        lancer()
        while en_cours:
            faits, _ = cf.wait(en_cours, return_when=cf.FIRST_COMPLETED)
            for f in faits:
                s = en_cours.pop(f)
                try:
                    p = f.result()
                except Exception:
                    p = ''
                cache[s] = {'p': p, 'd': aujourdhui.isoformat(), 'v': VERSION}
                lus += 1
                trouves += bool(p)
                if lus % 2000 == 0:
                    print(f'{lus} lus, {trouves} numéros', flush=True)
                    json.dump(cache, open(chemin_cache, 'w'), ensure_ascii=False, separators=(',', ':'))
            lancer()
    json.dump(cache, open(chemin_cache, 'w'), ensure_ascii=False, separators=(',', ':'))
    total = sum(1 for v in cache.values() if v['p'])
    print(f'Fini : {lus} sites lus, {trouves} numéros trouvés ce passage, {total} en tout dans le cache, '
          f'{len(a_faire) - lus} restent pour le prochain passage', flush=True)


if __name__ == '__main__':
    main()

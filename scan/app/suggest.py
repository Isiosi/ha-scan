"""Schlägt Absender, Dokumentart und Ordner vor. Gelernt wird nur aus den Namen der schon abgelegten Dateien.

Erwartet werden Namen wie «2026-03-01 Muster AG Rechnung Strom.pdf»: Datum, Absender, Rest.
Ein Vorschlag erscheint nur, wenn der Absender im Text des Briefes wirklich vorkommt
oder der Brief dieselbe Web-Adresse oder Firmennummer trägt wie ein früher abgelegter.
"""
import re
from collections import Counter, defaultdict

DATE = re.compile(r"^\d{4}(-\d{2}){0,2}[\s_-]+")
WORD = re.compile(r"[^\W_]+(?:[&+.'’-][^\W_]+)*")
# Wörter, die eine Dokumentart bezeichnen. Sie sind nie ein Absender.
KIND = re.compile(r"(rechnung|ausweis|auszug|vertrag|police|best[aä]tigung|bescheinigung|formular|plan|brief|schreiben|ubersicht|"
                  r"verzeichnis|quittung|beleg|mahnung|offerte|antrag|meldung|kundigung|anderung|erklarung|"
                  r"merkblatt|informationsblatt|vereinbarung|einladung|zeugnis|urkunde|verfugung|garantie|vollmacht|protokoll|"
                  r"anmeldung|aufnahme|versicherung|beitrag|pramie|senkung|anpassung|information(en)?|lieferschein|gutschrift|bericht)$")
LEGAL = re.compile(r"\b(AG|SA|GmbH|Sàrl|Genossenschaft|\w*[Ss]tiftung|Verein|Versicherungen?|Kantonsspital|Spital|Praxis|Treuhand|Immobilien|Verband)\b")
DOMAIN = re.compile(r"(?:@|www\.|https?://)([\w-]+(?:\.[\w-]+)*)\.(?:ch|com|org|net|swiss|li|de|eu)\b", re.I)
SKIP = {"neue", "neuer", "neues", "alte", "kopie", "scan", "entwurf", "unterlagen", "diverse", "test", "und", "der", "die", "das", "von", "fur", "mein", "qr"}


def fold(s):
    """Kleinschreibung ohne Umlaute, damit «Lüthy», «Luethy» und «LUTHY» gleich sind."""
    s = s.lower().replace("ß", "ss")
    s = re.sub(r"([aou])e(?=[a-z])", r"\1", s)
    return s.translate(str.maketrans("äöüàâéèêëîïôûùç", "aouaaeeeeiiouuc"))


def words(s):
    return WORD.findall(s)


class Names:
    """Alle bekannten Dateinamen, aufgeteilt in Absender und Rest."""

    def __init__(self, files):
        self.rows, later = [], Counter()
        for folder, name in files:
            stem = name.rsplit(".", 1)[0]
            dated = DATE.match(stem)
            w = words(DATE.sub("", stem))
            if w:
                self.rows.append({"folder": folder, "words": w, "key": [fold(x) for x in w],
                                  "date": stem[:10] if dated else "", "dated": bool(dated)})
                later.update({fold(x) for x in w[1:]})
        self.senders = defaultdict(list)
        for r in self.rows:
            r["sender"] = 0
            for n, k in enumerate(r["key"][:4], 1):
                if KIND.search(k) or k in SKIP or k[0].isdigit() or (n == 1 and (len(k) < 3 or not r["dated"])):
                    break
                self.senders[tuple(r["key"][:n])].append(r)
                r["sender"] = n
        self.count = {k: len(v) for k, v in self.senders.items()}
        self.all_folders = {f for f, _ in files}
        # Kommt «Film» immer nur als «Film Muster» vor, ist «Film» allein kein Absender.
        for key in list(self.senders):
            if len(key) > 1 and self.count[key] == self.count.get(key[:-1]) and self.count[key] > 1:
                self.senders.pop(key[:-1], None)


def recipient(text):
    """Wörter des Empfängers, damit man nicht selbst als Absender erscheint."""
    last = {fold(x) for x in re.findall(r"(?:geehrte[rs]?|Liebe[rs]?|Guten Tag|Hallo)\s+(?:Herr|Frau)?\s*(?:[\w.]+\s+)?([A-ZÄÖÜ][\w-]+)", text)}
    own = set(last)
    for line in text.splitlines():
        w = [fold(x) for x in words(line)]
        if 1 < len(w) <= 4 and last & set(w):
            own |= set(w)
    return own


def sender(names, text):
    """Bekannte Absender nach Sicherheit geordnet: [(Punkte, Schlüssel)]"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    folded = [" " + " ".join(fold(x) for x in words(ln)) + " " for ln in lines]
    own = recipient(text)
    domains = [fold(d).replace("-", "") for d in DOMAIN.findall(text)]
    greet = next((i for i, ln in enumerate(folded) if re.search(r" (grusse?|grussen) ", ln)), None)
    found = []
    for key, rows in names.senders.items():
        if set(key) <= own:
            continue
        phrase, glued = " " + " ".join(key) + " ", "".join(key).replace("-", "")
        # Auch «Musterbank» soll «Muster» finden, aber nur bei langen Namen.
        hits = [i for i, ln in enumerate(folded) if phrase in ln or (len(glued) > 5 and " " + " ".join(key) in ln)]
        web = sum(d == glued or d.startswith(glued) and len(glued) > 2 or len(glued) > 4 and glued in d for d in domains)
        if not hits and not (web and len(key) == 1):
            continue
        points = 6.5 * min(web, 1) + 2 * (web > 1) + min(len(hits), 5)
        points += 4 * any(i < 8 for i in hits)
        points += 3 * any(LEGAL.search(lines[i]) for i in hits)
        points += 3 * (greet is not None and any(greet < i <= greet + 4 for i in hits))
        points += 1.5 * (len(key) - 1) + min(names.count[key], 6) * .4
        found.append((points, key))
    found.sort(key=lambda x: -x[0])
    return found


def marks(text):
    """Kennzeichen eines Absenders: Web-Adressen und Firmennummern (UID)."""
    found = {fold(d) for d in DOMAIN.findall(text)}
    found |= {"che" + "".join(re.findall(r"\d", m)) for m in re.findall(r"CHE[-\s]?\d{3}[.\s]?\d{3}[.\s]?\d{3}", text)}
    return sorted(found)[:12]


def by_marks(learned, text):
    """Absender eines früheren Briefes mit demselben Kennzeichen, sofern es eindeutig ist."""
    here, owners = set(marks(text)), defaultdict(set)
    for entry in learned:
        for m in here & set(entry["marks"]):
            owners[m].add(entry["sender"])
    votes = Counter(next(iter(v)) for v in owners.values() if len(v) == 1)
    return votes.most_common(1)[0][0] if votes else None


def unknown(text):
    """Firmenname aus dem Briefkopf, wenn der Absender noch nie vorkam."""
    own = recipient(text)
    top = [ln.strip() for ln in text.splitlines() if ln.strip()][:14]
    # Steht die Web-Adresse auch als Name im Kopf, ist das der Absender.
    for d in dict.fromkeys(DOMAIN.findall(text)):
        label = fold(d).replace("-", "")
        for line in top:
            w = words(line)
            for n in range(min(4, len(w)), 0, -1):
                glued = "".join(fold(x) for x in w[:n])
                if len(glued) > 2 and label.startswith(glued) and len(glued) * 2 >= len(label) and not set(map(fold, w[:n])) & own:
                    return " ".join(x.title() if x.isupper() and len(x) > 4 or n > 1 and x.isupper() else x for x in w[:n])
    for line in [ln.strip() for ln in text.splitlines() if ln.strip()][:25]:
        m = LEGAL.search(line)
        part = re.split(r"[,|•·–]| - |\s{3,}", line)[0].strip()
        if m and 3 < len(part) < 45 and not part.startswith("Post CH") and LEGAL.search(part) and not ({fold(x) for x in words(part)} & own):
            return re.sub(r"\s+(AG|SA|GmbH|Sàrl)\b.*$", "", part)
    return None


def kinds(names, key, text, limit=3):
    """Dokumentarten, die du schon benutzt und die im Brief als Überschrift oder Stichwort vorkommen."""
    lines = [ln for ln in text.splitlines() if ln.strip()][:70]
    folded = [" " + " ".join(fold(x) for x in words(ln)) + " " for ln in lines]
    known, same = {}, Counter()
    for r in names.rows:
        for w, k in zip(r["words"], r["key"]):
            if KIND.search(k) and len(k) > 4:
                known.setdefault(k, Counter())[w] += 1
                same[k] += bool(key) and tuple(r["key"][:len(key)]) == key
    out = []
    for k, spelled in known.items():
        hits = [i for i, ln in enumerate(folded) if " " + k + " " in ln]
        if hits:
            short = min(len(words(lines[i])) for i in hits)
            points = (5 if short <= 3 else 3 if short <= 6 else 0) + 2 * (hits[0] < 30) + min(same[k], 4) + min(len(hits), 3) * .5
            out.append((points, spelled.most_common(1)[0][0]))
    out.sort(key=lambda x: -x[0])
    return [w for p, w in out if p >= 4][:limit]


def folders(names, key, kind, text, date="", limit=3):
    """Ordner, in denen Briefe dieses Absenders liegen. Nennt der Brief den Ordner selbst, zählt das mehr."""
    have, score = {fold(x) for x in words(text)}, Counter()
    newest = max((r["date"] for r in names.senders.get(key, ())), default="")
    for r in names.senders.get(key, ()):
        score[r["folder"]] += 1 + 2.5 * bool(kind and fold(kind) in r["key"]) + 1.5 * (r["date"] == newest)
    for f in score:
        score[f] += 6 * any(len(w) > 6 and w not in key and w in have for w in map(fold, words(f.split("/")[-1])))
    if date[:4].isdigit():
        # «Steuern 2024/Versicherung» ist für einen Brief von 2026 kaum richtig, ausser es gibt ihn auch für 2026.
        year = int(date[:4])
        fits = {year, year - 1} if date[5:7] in ("01", "02", "03") else {year}
        for f in score:
            found = {int(y) for y in re.findall(r"(?<!\d)20\d\d(?!\d)", f)}
            sibling = re.sub(r"20\d\d$", "", f)
            if found and not found & fits and not (sibling != f and any(sibling + str(y) in names.all_folders for y in fits)):
                score[f] *= .2
    out = []
    for f, _ in score.most_common(limit):
        # «Steuern 2025»: Gibt es den Ordner auch für das Jahr des Briefes, kommt der zuerst.
        m = re.search(r"^(.*\D)(20\d\d)$", f)
        if m and date[:4].isdigit():
            year = int(date[:4])
            years = [year - 1, year] if date[5:7] in ("01", "02", "03") else [year]
            out += [x for x in (m[1] + str(y) for y in years) if x in names.all_folders]
        out.append(f)
    return list(dict.fromkeys(out))[:limit]


def suggest(names, text, date="", learned=()):
    ranked = sender(names, text)
    key = ranked[0][1] if ranked and ranked[0][0] >= 7 else None
    known = by_marks(learned, text)
    if known and not (key and ranked[0][0] >= 14):
        k = tuple(fold(x) for x in words(known))
        options = [k[:n] for n in range(len(k), 0, -1) if k[:n] in names.senders]
        key = max(options, key=lambda x: names.count[x], default=key)
    name = None
    if key:
        spelled = Counter(" ".join(r["words"][:len(key)]) for r in names.senders[key])
        name = spelled.most_common(1)[0][0]
    kind = kinds(names, key, text)
    return {"sender": name or known or unknown(text), "known": bool(key or known), "kinds": kind,
            "folders": folders(names, key, kind[0] if kind else None, text, date) if key else []}


def learn(name, text):
    """Was nach dem Ablegen gemerkt wird: Absender laut Dateiname und die Kennzeichen des Briefes."""
    row = Names([("", name)]).rows
    found = marks(text)
    if not row or not row[0]["sender"] or not found:
        return None
    return {"sender": " ".join(row[0]["words"][:row[0]["sender"]]), "marks": found}

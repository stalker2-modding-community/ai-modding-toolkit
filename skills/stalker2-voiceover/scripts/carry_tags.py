"""Carry the Higgs tags of approved source-language lines onto their translations.

usage: python -I carry_tags.py <pairs.json> <out.json>
pairs.json: [{"sid": "<phrase SID>", "source": "<tagged source text>", "target": "<plain translated subtitle>"}, ...]
out.json:   the same list with "text": the translation with the source's tags in place.

Each tag goes into the same sentence of the translation, before the word at the same relative position in that
sentence; tags before the first word stay at the start. When the sentence counts differ, sentences are matched by
relative position. Bracketed stage directions such as "(shows the note)" and guillemets are dropped from the target.
Stress marks are not carried: the target text has none. Read the result before generating: word order differs
between languages, so a tag can land right before a stressed word (see references/generation.md).
"""
import json, re, sys

TAG = re.compile(r'<\|[^|]*\|>')
SENT = re.compile(r'(?<=[.!?…])\s+')


def tag_positions(src):
    """[(sentence index, share of the sentence's words before the tag, sentence count, tag)]"""
    out = []
    sents = SENT.split(src.strip())
    for si, s in enumerate(sents):
        parts, tags = TAG.split(s), TAG.findall(s)
        total = len(TAG.sub('', s).split())
        before = 0
        for k, tg in enumerate(tags):
            before += len(parts[k].split())
            out.append((si, before / max(total, 1), len(sents), tg))
    return out


def carry(src, target):
    target = re.sub(r'\s*\([^)]*\)', '', target.replace('«', '').replace('»', ''))
    words = [s.split() for s in SENT.split(target.strip())]
    ins = {}
    for si, frac, n_src, tg in tag_positions(src):
        tsi = si if n_src == len(words) else min(len(words) - 1, round(si * len(words) / max(n_src, 1)))
        wi = 0 if frac == 0 else min(len(words[tsi]) - 1, max(1, round(frac * len(words[tsi]))))
        ins.setdefault((tsi, wi), []).append(tg)
    return ' '.join(' '.join(''.join(ins.get((si, wi), [])) + w for wi, w in enumerate(ws))
                    for si, ws in enumerate(words))


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    pairs = json.load(open(sys.argv[1], encoding='utf-8'))
    for p in pairs:
        p['text'] = carry(p['source'], p['target'])
        print('%s: %s' % (p['sid'], p['text']))
    json.dump(pairs, open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()

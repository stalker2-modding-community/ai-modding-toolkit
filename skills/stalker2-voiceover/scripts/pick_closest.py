"""Rank translated takes by how close their delivery is to the approved source-language take of the same line.

usage: python -I pick_closest.py --source <approved take.wav> --source-ref <voice ref, source language>
                                 --target-ref <voice ref, target language> <candidate take.wav>...
Needs praat-parselmouth, numpy and soundfile (analyze_take.py sits next to this script).

Each take's pitch is measured against its own language's reference clip, so a voice that sits higher in one
language is not punished. Compared: median pitch and pitch range (semitones), share of time in pauses, number of
pauses, and whether the last phrase falls or rises (a statement turned into a question costs most). Prints the
candidates best first; the first one is the pick. Moves nothing.
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_take as A  # noqa: E402


def dist(u, e):
    d = abs(u['med'] - e['med']) / 2 + abs(u['rng'] - e['rng']) / 3 + abs(u['pause_share'] - e['pause_share']) * 6
    d += abs(u['npause'] - e['npause']) * 0.4
    if (u['end_slope'] < -1.5 and e['end_slope'] > 1.5) or (u['end_slope'] > 1.5 and e['end_slope'] < -1.5):
        d += 2
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--source', required=True)
    ap.add_argument('--source-ref', required=True)
    ap.add_argument('--target-ref', required=True)
    ap.add_argument('takes', nargs='+')
    a = ap.parse_args()
    u = A.features(a.source, A.median_pitch(a.source_ref))
    tref = A.median_pitch(a.target_ref)
    for score, t in sorted((dist(u, A.features(t, tref)), t) for t in a.takes):
        print('%.2f %s' % (score, t))


if __name__ == '__main__':
    main()

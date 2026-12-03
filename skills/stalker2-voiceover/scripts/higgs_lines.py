"""Voice script lines on a local GPU with Higgs Audio v3, keeping only takes whose length fits the text.

usage: python -I higgs_lines.py --higgs-src <dir> --model <dir> <lines.json> <out_dir> [--takes 1] [--tries 6]

--higgs-src  your checkout of github.com/Saganaki22/Higgs_v3-TTS-ComfyUI (tested at v0.1.9). Only its native.py
             (the plain PyTorch path) is imported; ComfyUI is not needed. Env HIGGS_SRC works too.
--model      the bosonai/higgs-tts-3-4b folder: either the folder holding config.json, or a Hugging Face cache
             "snapshots" folder (its newest snapshot is used). Env HIGGS_MODEL works too.
lines.json   {"refs": {"<speaker>": {"wav": "<reference clip>", "text": "<exact words of the clip>"}},
              "lines": [{"n": 1, "sid": "<phrase SID>", "speaker": "<speaker>", "text": "<tagged text>"}, ...]}

Per line, seeds are tried in order (2024 first: it won most listening tests). A take is written only when its length
fits the text (about 13 characters per second, see expected()); a run-away or clipped take is dropped and the next
seed tried. Writes <out_dir>/<NN>_<sid>/s<seed>.wav, <out_dir>/log.json and <out_dir>/all.wav (every kept take in
order, for one listening pass). Runs on CUDA, and on AMD under a ROCm build of torch (also addressed as "cuda").
Nothing is downloaded: the model and the Higgs code must already be on disk.
"""
import argparse, json, os, re, sys, time
from types import SimpleNamespace

import numpy as np
import soundfile as sf
import torch

SEEDS = [2024, 7, 11, 99, 123, 555, 31337, 4242]
TOKENS_PER_S = 30  # observed: 105 audio tokens give 3.5 s


def expected(text):
    """Rough spoken length in seconds of a tagged line, and the accepted window."""
    pauses = text.count('<|prosody:pause|>') * 0.55 + text.count('<|prosody:long_pause|>') * 1.1
    secs = len(re.sub(r'<\|[^|]*\|>', '', text)) / 13 + pauses
    return secs, (0.55 * secs, 1.7 * secs + 0.6)


def model_dir(path):
    if os.path.isfile(os.path.join(path, 'config.json')):
        return path
    snaps = [os.path.join(path, d) for d in os.listdir(path)] if os.path.isdir(path) else []
    snaps = [d for d in snaps if os.path.isfile(os.path.join(d, 'config.json'))]
    if not snaps:
        sys.exit('no model at %s' % path)
    return max(snaps, key=os.path.getmtime)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('lines')
    ap.add_argument('out_dir')
    ap.add_argument('--higgs-src', default=os.environ.get('HIGGS_SRC'))
    ap.add_argument('--model', default=os.environ.get('HIGGS_MODEL'))
    ap.add_argument('--takes', type=int, default=1, help='good takes to keep per line')
    ap.add_argument('--tries', type=int, default=6, help='seeds to try per line (at most %d)' % len(SEEDS))
    a = ap.parse_args()
    if not 1 <= a.tries <= len(SEEDS):
        sys.exit('--tries must be 1..%d' % len(SEEDS))
    if not a.higgs_src or not a.model:
        sys.exit('give --higgs-src and --model (or set HIGGS_SRC and HIGGS_MODEL)')
    sys.path.insert(0, a.higgs_src)
    import native  # Higgs_v3-TTS-ComfyUI's plain PyTorch implementation

    script = json.load(open(a.lines, encoding='utf-8'))
    mdir = native.Path(model_dir(a.model))
    dev, dtype = torch.device('cuda:0'), torch.bfloat16
    model = native.build_native_model(native.read_config(mdir), dtype, 'sdpa')
    native.load_native_weights(model, mdir, dev, dtype)
    model.to(dev).train(False)
    bundle = SimpleNamespace(model=model, tokenizer=native.load_tokenizer(mdir), attention='sdpa',
                             codec=native.HiggsAudioCodec.from_pretrained(mdir, device=dev, dtype=torch.float32))

    sr = native.SAMPLE_RATE
    os.makedirs(a.out_dir, exist_ok=True)
    log, joined = [], []
    for line in script['lines']:
        ref = script['refs'][line['speaker']]
        secs, (lo, hi) = expected(line['text'])
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', line['sid']) or line['sid'].strip('.') == '':
            sys.exit('line %s: sid %r is not a plain file name' % (line['n'], line['sid']))
        ldir = os.path.join(a.out_dir, '%02d_%s' % (line['n'], line['sid']))
        os.makedirs(ldir, exist_ok=True)
        kept, tried = [], []
        for seed in SEEDS[:a.tries]:
            t = time.time()
            out = native.generate_higgs_audio(
                bundle, text=line['text'], reference_audio=None, reference_audio_path=ref['wav'],
                reference_text=ref['text'], max_new_tokens=min(1536, int((hi * 1.3 + 1) * TOKENS_PER_S)),
                temperature=0.8, top_p=0.95, top_k=50, seed=seed, trim_reference_audio=True,
                silence_threshold_db=-42.0, max_reference_seconds=30.0)
            audio = out['waveform'].detach().cpu().float().reshape(-1).numpy() if isinstance(out, dict) else out
            audio = native.trim_silence_edges(torch.from_numpy(audio), sr, -45.0).numpy()
            dur = len(audio) / sr
            ok = lo <= dur <= hi
            tried.append({'seed': seed, 'dur': round(dur, 2), 'ok': ok})
            print('%02d %s s%d %.1fs (want %.1f-%.1f) %s [%.0fs]' % (line['n'], line['sid'], seed, dur, lo, hi,
                  'ok' if ok else 'DROP', time.time() - t), flush=True)
            if ok:
                sf.write(os.path.join(ldir, 's%d.wav' % seed), audio, sr)
                kept.append(audio.astype(np.float32))
                if len(kept) == a.takes:
                    break
        log.append(dict(line, expected=round(secs, 2), tries=tried, kept=len(kept)))
        json.dump(log, open(os.path.join(a.out_dir, 'log.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        for k in kept:
            joined += [k, np.zeros(int(1.0 * sr), np.float32)]
        if joined:
            sf.write(os.path.join(a.out_dir, 'all.wav'), np.concatenate(joined), sr)
    short = ['%02d' % x['n'] for x in log if x['kept'] < a.takes]
    print('done: %d lines, short of takes: %s' % (len(log), short or 'none'), flush=True)


if __name__ == '__main__':
    main()

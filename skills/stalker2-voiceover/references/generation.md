# Generating voice takes on a local GPU

## Contents
- What was used, and what lost
- Setup
- References
- Script
- Tagging
- Generating
- Translations
- Checking takes
- Review site
- Traps

Tested on one voiced mod quest (about 270 approved lines, five speakers, Ukrainian and English): Higgs Audio v3 on an
AMD RX 7900 XTX under Linux with a ROCm build of torch. A CUDA build of torch should work the same way (untested).
The user listens to every take and approves it; nothing here judges quality on its own.

## What was used, and what lost
- **Higgs Audio v3** (`bosonai/higgs-tts-3-4b`): text to speech that clones a voice from a short reference clip and
  reads inline emotion and prosody tags. Chosen in an A/B listening test on the same lines.
- Lost the A/B: OmniVoice (flat intonation, the clone drifted toward another vanilla voice), the modder performing the
  lines and Seed-VC (v1 and v2) converting them to the game voice, and StyleTTS2 followed by Seed-VC.
- Higgs has no accent or instruction input: accent and timbre come from the reference clip, tone from the tags.

## Setup
The user installs these; the scripts download nothing.
1. Python 3.12 venv with torch and torchaudio 2.8 (ROCm 6.4 build on AMD, CUDA build on NVIDIA), transformers 5.5,
   numpy, soundfile, safetensors, tokenizers.
2. A checkout of `github.com/Saganaki22/Higgs_v3-TTS-ComfyUI` at v0.1.9. `scripts/higgs_lines.py` imports only its
   `native.py`, the plain PyTorch path; ComfyUI itself is not needed. Read that file before running it: it is
   third-party code.
3. The model weights `bosonai/higgs-tts-3-4b` from Hugging Face (4B parameters, run in bf16 on a 24 GB card).
   Their licence is Boson AI's Research and Non-Commercial License (the ComfyUI node code is MIT): check its terms
   before publishing a mod with generated voices.
4. For checks: a second venv with `praat-parselmouth` and numpy (`analyze_take.py`).

Only one generation ran on the GPU at a time: jobs were queued on a lock file
(for example `flock <lockfile> python -I higgs_lines.py ...`).

## References
- One clip per speaker and language: a few calm vanilla lines of that voice joined into 20 to 30 s, plus the exact
  words spoken in it (`text` in the script).
- Vanilla voice lines are loose WAV originals in the kit:
  `<kit>/O/Voices/<English(US) or Ukrainian(UA)>/S2_Live/VO_<speaker>_<key>.wav` (references/lipsync.md); their
  words are the subtitles of the same phrase SID (stalker2-localization).
- A reference in the wrong mood colours every take. For a voice that also shouts, keep a second, angry reference
  and use it only for those lines.
- The accent comes from the clip, so each language got its own reference in that language.

## Script
`{"refs": {...}, "lines": [{"n", "sid", "speaker", "text"}]}`, one file per speaker and language, in dialog order.
`sid` is the phrase SID, so a take maps one to one to a subtitle and later to `VO_<speaker>_<PhraseSID>`.
Do the game's original language (Ukrainian) first: its approved takes become the model for the translations.

## Tagging
Tags seen working: `<|prosody:expressive_low|>`, `<|prosody:expressive_high|>`, `<|prosody:pitch_low|>`,
`<|prosody:pause|>`, `<|prosody:long_pause|>`, `<|prosody:speed_slow|>`, `<|emotion:bitterness|>`,
`<|emotion:determination|>`, `<|emotion:amusement|>`, `<|emotion:surprise|>`, `<|emotion:anger|>`,
`<|emotion:contemplation|>`.
- Higgs won the A/B even untagged; with tags it was preferred again, for stronger emotion.
- What worked: `expressive_low` at the start of the line, the strong emotion late in the sentence.
- One tag per sentence start. Two tags stacked together leak a glitch into the audio.
- A tag right before a word can break that word's stress: keep tags away from words with a hard stress.
- An early `determination` in a short line makes it too intense. `expressive_high` openings were liked less than
  `expressive_low`.
- Ukrainian stress: a combining acute (U+0301) after the stressed vowel is honoured. Capitals and hyphens are not.
  In English, capitals do give emphasis.
- No tag exists for some moods (suspicion, annoyance): use nearby ones (`pitch_low`, `speed_slow`, `anger`) and
  generate a few alternatives for the user to pick from.

## Generating
`python -I scripts/higgs_lines.py --higgs-src <checkout> --model <weights> <script.json> <out_dir>`
- Seeds go in a fixed order, 2024 first; seed 2024 won most picks, so one take per line is usually enough.
- Tagged lines sometimes run away (50 s for an 8 s line) or stop early. The script keeps a take only when its
  length fits the text (about 13 characters per second, tags for pauses added) and otherwise tries the next seed.
- A line the user dislikes: change the tags or the words and regenerate. Do not time-stretch, pitch-shift or splice
  takes.
- Output is 24 kHz mono. Pad about 0.1 s of trailing silence before Wwise import (SKILL.md, step 1).

## Translations
Generate translations only after the source line is approved, and copy its delivery:
- Put each of its tags in the same sentence of the translation, at the same point of the thought; the tagging rules
  above still apply (never right before a stressed word).
- Drop stage directions in brackets from the subtitle text.
- When the take misses the source's delivery, `scripts/analyze_take.py` on both shows where (pitch level, pauses,
  statement or question ending); measure each against its own language's reference.

## Checking takes
- `scripts/analyze_take.py --ref <reference.wav> <take>...` prints length, pauses, syllable rate, pitch against the
  speaker's reference in semitones, and whether each phrase ends falling (statement) or rising (question). Useful to
  explain a note such as "sounds like a question" in numbers. The pitch range is set for male voices; pass
  `--female` for a female speaker.
- Wrong voice: a speaker-embedding model (for example WavLM x-vectors) flags takes that sit closer to another
  speaker's reference. Reliable for distinct voices, noisy for similar ones; the user approved many flagged takes.
- If the user changes a line's words while approving it, the subtitle must change to match.

## Review site
With hundreds of takes, the user needs a page to listen and give notes; build a small local one (not shipped here).
- Lists every line of every script in dialog order: speaker, language, subtitle, tagged text, the current take and
  any alternatives, each with a player. Approved lines are hidden by default.
- Per take: **Pick** (copies it to the approved folder), **Unpick**, and a free-text **note** ("too angry", "stress
  on the first syllable", "sounds like a question").
- Notes go to a file or small database the agent reads. The agent answers each one with exactly the asked change,
  one new take, never questions; when the note is unclear it makes several alternatives to pick from. It reports
  status (seen, working, regenerated) back to the page.
- A new note on a line cancels that line's running job. Jobs queue on one GPU lock.
- Superseded takes move to an archive folder; nothing is deleted.
- Local only (127.0.0.1), no accounts.

## Traps
- Keep the game's voice files and the generated takes out of a public repo: they are derived from GSC audio.
- A published mod with voices cloned from vanilla speakers is still built on GSC's recordings: check GSC's modding
  terms (or ask them) before release; this pack does not know where GSC stands on it.
- The speaker name used later in `VO_<speaker>_...` must have no `_` (SKILL.md, Traps).

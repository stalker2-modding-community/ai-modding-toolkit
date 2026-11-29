---
name: stalker2-mod-menus
description: "Gives a STALKER 2 mod an in-game settings page through a mod menu API: S2MM's own (Stalker 2 Mod Menu, MIT; Esc > MODS, values per save file) or the MCM API (Mod Configuration Menu), whose mods S2MM 1.3.0 can also show through its optional MCM bridge. Covers choosing one, the S2MM toolkit that writes the settings Blueprints, converting from MCM, and paste traps. Use when a mod needs player settings, must work under S2MM or MCM, or a value never arrives."
license: MIT
compatibility: Windows. STALKER 2 Zone Kit with S2MM's kit package; Python 3.8+; PowerShell
metadata:
  pack: STALKER 2 AI Modding Toolkit
  pack-version: "1.0.0"
  author: STALKER 2 AI Modding Toolkit contributors
  verified-on: "STALKER 2 Steam build 26123434 (game 2.1), Zone Kit 2.1.0, S2MM 1.0.0 to 1.3.0"
---

# In-game settings for a mod: the S2MM and MCM APIs

Two community menus give a mod a settings page: **S2MM** (Stalker 2 Mod Menu), which adds MODS under OPTIONS in the Esc
menu, and **MCM** (Mod Configuration Menu, by KynesPeace). A mod reaches players through S2MM's own API or the MCM API.
From 1.3.0 on, S2MM's optional MCM bridge also shows MCM mods in S2MM's MCM tab when MCM is installed; their values stay
in MCM. Writing an MCM provider, Blueprint basics and pastes: stalker2-blueprints. Cooking: stalker2-zonekit.

## Which API
| | S2MM's own API | MCM API |
|---|---|---|
| Players need | S2MM | MCM (with S2MM 1.3.0 and its bridge, also listed in S2MM's MCM tab) |
| The kit needs | S2MM's kit package | MCM's modder package (stalker2-blueprints, its MCM notes) |
| You write | a settings file and one script (Route A), or by hand (Route B) | the provider by hand |
| Rows | toggle, slider, number, choice, colour, key, button, header, info | bool, int, float (no range), dropdown, vector, key, button |

- A new mod: S2MM's API. A mod that must serve MCM players, or an existing MCM mod: stay on the MCM API; players who
  also have S2MM 1.3.0 and its bridge see it in S2MM's MCM tab, unchanged. Use one API per mod.
- MCM mods and the bridge (what does not list, coming from 1.2.0, where MCM mods ran without MCM, tests):
  references/mcm-in-s2mm.md.

## What is proven and what is not (build 26123434)
- Proven in game, S2MM's API (1.0.0 to 1.3.0): registering from a mod actor; every control type; values at load and on
  change, per save file; a mod built on S2MM loads without S2MM (no settings, no crash); saves made with S2MM load after
  it is removed; `s2mm_make.py` made a working demo mod; mods made with earlier toolkits run unchanged on 1.3.0.
- Proven in game, S2MM 1.3.0's bridge: MCM mods list in the MCM tab when MCM is installed;
  a Float change made there reached the mod and MCM (other row types shown, not changed in a test).
- Not observed: a toolkit button press reaching the mod's own Branch. NOT yet played: `s2mm_convert_mcm.py` on a real MCM
  mod. Not tried in game: `S2MM_Get("s2mm", "api")`. Not yet seen in the kit: a label with `"` or a line break pasted
  from the made graph. Say so to the user and test first.

## You need (S2MM's own API)
1. **S2MM's kit package** (the `S2MM` folder from the S2MM Modder Toolkit download) copied into
   `<Zone Kit>\Stalker2\Mods\S2MM`. The mod builds against it; it is never packed into the mod.
2. The mod's `.uplugin` lists S2MM: `"Plugins": [ { "Name": "S2MM", "Enabled": true } ]`.
3. Players install S2MM. Say so on the mod page. Without it the mod runs on its defaults.

## Route A: the toolkit (recommended)
Scripts in `scripts/` (the same files as in the S2MM Modder Toolkit).
1. Write `<kit>/Stalker2/Mods/<Mod>/S2MM/s2mm_settings.json` (format: references/s2mm-api.md, "Settings file"), in the
   mod's folder, never in the skill folder: a skill update replaces that folder. Check it outside the kit:
   `python scripts/lib/s2mm_settings.py check <that file>`.
2. Kit open, the mod picked: **File > Execute Python Script** > `s2mm_make.py` (it also runs headless; see stalker2-zonekit).
   It makes `/<Mod>/S2MM/BP_<Mod>_S2MM` (the settings actor, one variable per setting) and `BP_<Mod>_S2MMSubsystem` (the
   starter), adds the dependency, and writes `<Mod>/S2MM/out/`: two pastes, a copy window and `SESSION_GUIDE.md`.
3. The user follows `SESSION_GUIDE.md`: open `BP_S2MM_Manager` first (so pasted references resolve), then each paste goes
   into a CLEARED Event Graph, compile, save.
4. Package. In game: Esc > MODS > S2MM tab > the mod.
5. Settings changed later: edit the file, rerun the script, redo the first paste.

## Route B: by hand
The API is on `/S2MM/Core/BP_S2MM_Manager` (Get Actor Of Class). Full table and click-by-click steps: references/s2mm-api.md.
- An actor implementing `/S2MM/API/BPI_S2MM_Provider` (Class Settings > Implemented Interfaces; Python cannot add an
  interface in this kit) gets **S2MM_Register** (`S2MM_AddMod`, then one `S2MM_Add*` call per setting) and
  **S2MM_OnValue** (read `LastMod`, `LastID`, `LastValue`, `LastBool`, `LastInt`, `LastFloat` on the manager).
- `S2MM_Get(ModID, SettingID)` answers at once (`Result*` on the manager), even before the mod registered.
- A `ModWorldSubsystem` keeps the actor alive (spawn it on Tick when not valid). S2MM looks for providers
  every 5 s for the first 90 s of game time, then every 30 s, and at once when the menu opens or a save loads (1.3.0).

## Route C: an existing MCM mod
First answer: change nothing. It keeps serving MCM players, and with S2MM 1.3.0 and its bridge it lists in S2MM's MCM tab
as it is (MCM must be installed; references/mcm-in-s2mm.md).
Converting is optional (gains ranges, sliders, info lines; players then need S2MM and start from defaults). The converter
`scripts/s2mm_convert_mcm.py` is EXPERIMENTAL (order, headings and values wired from variables can come out wrong; not yet
run on a published MCM mod): it reads the mod's Blueprints (read only) and writes `<Mod>/S2MM/out/s2mm_settings.json` plus
`conversion_report.md`; check every line, then Route A, swap the reads, remove MCM. Details: references/convert-mcm.md.

## How values flow (read when "the value never arrives")
- On load, S2MM sends every stored value to its mod through S2MM_OnValue, and again on each change. A setting with no
  stored value sends nothing on load: the variable keeps its default (`s2mm_make.py` sets it from the file).
- Values are kept per save file (no game save needed); S2MM writes its settings file a second after the last change and
  when the menu closes. A new game, or a save from before S2MM, starts from the values of the save made last.
- MCM mods shown through the bridge keep their values in MCM; S2MM stores none of them.
- The load push re-sends a button's stored value (`0`): a button handler must check `LastValue == "press"`.
- `ModID` and setting ids are the storage keys: keep them the same forever, or players' values reset.

## Traps (references/blueprint-traps.md)
- A typed `0` or `false` pin default is DROPPED on paste and the function's own default wins: use `Max(k, k)` for an int
  literal and `Not(true)` for false. Read every typed default back from an export.
- Some "Get" nodes are action nodes in this kit: written as pure they are dropped and read 0. A class pin default
  survives a paste only if that asset is loaded. Key events on a mod actor never fire beside mods that consume every key:
  poll `PlayerController.WasInputKeyJustPressed` on Tick.

## Check before handing over
1. Re-export each pasted Blueprint (the T3D exporter in stalker2-blueprints): compare node kinds and counts with the
   paste, list class pins with no default and no link.
2. In game: change each setting, reload without saving, confirm the value held; load another save, confirm its own values;
   a button fires on press and NOT on load.

## References
- references/s2mm-api.md: the settings file, setting types, the full S2MM API, the 1.3.0 author rules, by-hand steps,
  per-save details.
- references/mcm-in-s2mm.md: MCM mods and S2MM 1.3.0's bridge: how it works, what does not list, coming from 1.2.0, tests.
- references/convert-mcm.md: type mapping, what the converter cannot read, swapping reads, removing MCM.
- references/blueprint-traps.md: paste and kit facts proven while building S2MM.

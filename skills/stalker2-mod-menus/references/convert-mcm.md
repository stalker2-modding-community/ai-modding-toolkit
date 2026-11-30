# Converting a mod made for MCM to S2MM

MCM's API and how it calls providers: the stalker2-blueprints skill (its MCM notes). The converter uses only MCM's public
function names and reads only the user's own mod. Converting is optional: see "Convert or not".

## Contents
- Convert or not
- Running the converter
- Type mapping
- What it cannot read
- After the conversion

## Convert or not
- **Keep the MCM API:** since S2MM 1.3.0, players who have both S2MM and MCM installed (with S2MM's MCM bridge) see the
  mod's settings in S2MM's MCM tab, with S2MM's controls; the values stay in MCM. Nothing to change, and the
  mod keeps working for players who use only MCM. Details and limits: SKILL.md, Route C.
- **Move to S2MM's API:** ranges and sliders for numbers, info lines, a mod that needs only S2MM. The mod's settings page
  then needs S2MM, and players start from the mod's defaults (the converted mod has new ids, so values set before in MCM,
  or in S2MM 1.2.0 through the MCM API, do not carry over): say so in the changelog.

## Running the converter
EXPERIMENTAL. Known limits: with several graphs or categories, settings can come out in another order or under the wrong
heading; values wired in from variables (MCM passes the CURRENT value there) and texts worked out at run time are not read.
Read the report line by line and check every setting in game.
1. Back up the mod folder. S2MM's kit package must be in the kit (SKILL.md, "You need"); MCM's kit files too, as the mod
   already needs them to compile.
2. Write the mod folder name in `scripts/s2mm_convert.txt` (one line), or set `S2MM_CONVERT_MOD`.
3. Kit open with the mod: File > Execute Python Script > `s2mm_convert_mcm.py`. Last line of
   `<kit>/Stalker2/Mods/<Mod>/S2MM/out/s2mm_convert_report.txt`: `ALL DONE` or `FAILED` with the reason.
4. Read `conversion_report.md` in the same folder: Converted, Not converted, Notes, Reads to swap.

How it works: exports each Blueprint of the mod as T3D, finds `RegisterModSetting` calls (K2Node_Message or CallFunction),
reads each pin's typed value (option lists also from a Make Array of typed values; anything else wired in is reported as
computed), and records `GetModSetting` reads with the outputs used.
One header per MCM category. Several MCM mod ids in one mod: all go under one S2MM mod (a note says so).

## Type mapping
| MCM type (E_MCM_SettingType) | S2MM type | Notes |
|---|---|---|
| Bool | `toggle` | |
| Int | `intnumber` | MCM numbers have no range; for a slider set `intslider` with `min` / `max` |
| Float | `number` | keeps MCM's controller step (0.1 if none); `slider` with `min` / `max` for a slider |
| ComboBox | `choice` | variable = option index; `|` in an option becomes `/` |
| Vector | `color` (three number boxes) | Vector variable. S2MM has no free three-number setting, so it is a colour row, ranged by its default: 0 to 1 when no part is above 1, else 0 to 255. A part below 0 or above 255 (a position, an angle) fails the settings check. The report's note says which case; if it is not a colour, drop the row or add three number rows by hand |
| Rotator | `color` (three number boxes) | pitch, yaw, roll as a Vector; make a Rotator where used. Same limits as Vector: a negative angle or one above 255 fails the check |
| Button | `button` | a press reaches S2MM_OnValue with LastValue `press`; move the mod's MCM press logic to the made Branch |
| Keybind | `key` | the variable is the key's NAME (String). The default is left empty and the settings check stops until it is written. `None` = the player cleared it |
| String, Transform | not converted | S2MM has no text field or transform setting |

## What it cannot read
- A setting id, type, default or option list wired from other nodes (worked out at run time). The report names each one.
  Write those values into the settings file by hand.
- Settings registered from C++ or from another plugin.
- A type number that is not one of the ten above: the row goes to Not converted with the type named, and the run goes on.

## After the conversion
1. Check `<Mod>/S2MM/out/s2mm_settings.json` (labels, defaults, options), copy it one folder up to
   `<Mod>/S2MM/s2mm_settings.json`, run `s2mm_make.py` (SKILL.md, Route A).
2. Swap each read in the report: Get Actor Of Class (`BP_<Mod>_S2MM`) > Cast > the variable with the setting's name, wired
   where the MCM value went; delete the MCM node. Or `S2MM_Get` on the manager.
3. Remove the MCM interface (Class Settings > Implemented Interfaces > trash), the remaining MCM calls, and the
   `ModConfigurationMenu` entry from the `.uplugin`. Restart the kit, compile, Package.
4. Mod page: S2MM is the requirement now, MCM is not. Players who use only MCM lose the settings page.

Not yet done on a real published MCM mod: the converter was built against MCM's public names and checked on a test
Blueprint with Bool, Int, Float, ComboBox, Vector and String settings (Keybind, Button and Rotator not in a run of the
current script). Treat its first real run as a test and read the report line by line.

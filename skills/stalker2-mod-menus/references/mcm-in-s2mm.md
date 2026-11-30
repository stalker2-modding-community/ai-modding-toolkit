# MCM mods and S2MM (S2MM 1.3.0: the optional MCM bridge)

From 1.3.0 on, S2MM can show mods made for the Mod Configuration Menu (MCM, by KynesPeace) in its own menu, through an
optional bridge. MCM stays the menu those mods belong to: it must be installed, and it keeps their values. How a provider
is written against MCM's API: the stalker2-blueprints skill (its MCM notes). Stamped for build 26123434, S2MM 1.3.0.

## Contents
- How the bridge works
- What an MCM mod author does
- What does not list in S2MM
- Coming from S2MM 1.2.0
- Testing an MCM mod with the bridge
- Proven and untested

## How the bridge works
- The bridge is a separate small kit mod in the same download as S2MM (`S2MMCompat`). It talks to MCM through MCM's
  public interface, the way any MCM mod does. It contains no MCM file.
- It works only when **MCM is installed too**. Without MCM the bridge does nothing and S2MM runs alone.
- Mods made for MCM list in S2MM's **MCM** tab (group `MCM`, reserved for this), drawn with S2MM's own
  controls.
- **Values stay in MCM**, saved by MCM, per save. S2MM stores no value of the MCM tab. A change in S2MM reaches the mod at
  once: the bridge calls `SetModSetting` on MCM's manager, then `ApplyMCMSettings` on that mod's provider; a button calls
  `TriggerButtonAction`.
- MCM's own menu (its own key, F9 by default) works as before; both menus show the same values.
- Timing: the bridge first looks 6 s after the world starts, then every 3 s until 90 s, then every 30 s, and each time
  S2MM's menu opens (values are read back from MCM then). A provider spawned late is picked up on the next look.

## What an MCM mod author does
- Nothing. Keep the MCM API and the `.uplugin` dependency on `ModConfigurationMenu`. The mod works for players with MCM
  alone, and also lists in S2MM's MCM tab for players who have S2MM 1.3.0 and its bridge.
- Talk only to `BPI_MCM_API`, `BPI_MCM_SettingsProvider` and `E_MCM_SettingType`, and register everything inside
  `RegisterMCMSettings`. Re-read all your settings in every `ApplyMCMSettings`.
- Mod page wording that fits: "Requires MCM. With S2MM 1.3.0 and its MCM bridge, the settings also show in S2MM's menu."
- Wanting ranges, sliders or info lines, or a mod that needs only S2MM: move to S2MM's own API (SKILL.md, Route C).

## What does not list in S2MM
- Settings that a DLL or Lua mod writes into MCM's manager directly, not through a Blueprint provider. MCM's public API
  has no call that lists every setting, so the bridge cannot find them. They stay in MCM's own menu. Tested with three
  published mods of this kind, MCM and S2MM 1.3.0 together: 5 minutes, no crash.
- A mod that goes past the two interfaces and the enum (reads MCM's own variables or save data, uses MCM's widgets):
  not tried with the bridge.

## Coming from S2MM 1.2.0
- S2MM 1.2.0 answered the MCM API itself, so MCM mods ran with no MCM installed. 1.3.0 does not: an MCM mod needs MCM
  again. Players who ran MCM mods on S2MM 1.2.0 alone install MCM (and the bridge, to keep them in S2MM's menu).
- Values a player set for MCM mods inside S2MM 1.2.0 were stored by S2MM; they are not carried to MCM. Those mods start
  from what MCM has for them. Reasoned from the design, not tested.
- Old mod page wording "Requires MCM, or S2MM 1.2.0 or later" is out of date: write "Requires MCM".

## Testing an MCM mod with the bridge
1. MCM, S2MM 1.3.0 and the bridge installed. Load a save, wait 10 s, Esc > MODS > MCM tab: the mod is listed.
2. Change one row of every type the mod uses: the mod reacts at once. Open MCM's own menu: it shows the same value.
3. Change a value in MCM's own menu, then open S2MM's menu: it shows the new value.
4. A button row: press it in S2MM; the mod reacts as it does for a press in MCM.
5. Once with the bridge removed (MCM and S2MM kept): the mod works in MCM's menu, S2MM runs on.
6. Once without MCM: check what your mod does then (whether a mod with the `ModConfigurationMenu` dependency loads
   without MCM is not known). S2MM shows no MCM tab and runs on.

## Proven and untested
- Proven in game (build 26123434, S2MM 1.3.0): an MCM mod listed in the MCM tab with Float, Bool, ComboBox and Keybind
  rows and headers, driven with mouse and keyboard; one Float change made in S2MM held after a save reload and showed in
  MCM's own menu; MCM's own menu still works; S2MM alone without MCM (the bridge does nothing); three DLL / Lua mods that
  write into MCM's manager beside MCM and S2MM 1.3.0 (they stay in MCM's menu, no crash).
- Not tested: the gamepad on MCM-tab rows; changing a row other than Float through the bridge; Button, Vector, String,
  Transform and Rotator rows; an MCM mod without MCM installed; values set in S2MM 1.2.0 for MCM mods after the update
  to 1.3.0; a mod that goes past the interfaces.

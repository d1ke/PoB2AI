# Mod support in PoB (PoE2): coverage report and triage

Build advice from PoB is only as good as the mods PoB understands. A line PoB cannot parse is shown as
"(Not supported in PoB yet)" and adds nothing to the calculation, so an agent comparing items or passives
silently undervalues it. This page explains the report that measures this and records where the gaps are.

## The report

```
cd ai
python -m pob2ai mod-support --summary                       # counts per category
python -m pob2ai mod-support --category affix:Item           # line groups for one category
python -m pob2ai mod-support --category tree --triage untriaged --limit 20
python -m pob2ai mod-support --fresh --summary               # re-parse with the current ModParser.lua
```

- Engine method `mod_support` (`pob2ai/lua/mod_support.lua`, headless only) walks PoB's data and parses every
  line the way the UI does (multi-line mods combined like `Item.lua` / `PassiveTree.lua`).
  Python: `PobEngine().mod_support(categories, fresh=False)`; percentages and triage: `pob2ai/mod_support.py`.
- Statuses: `ok`, `ignored` (the parser knows the line and drops it, e.g. "+5 to any Attribute", handled by the
  tree), `partial` and `unsupported` (both shown as "Not supported" in the UI).
- Not-ok lines are grouped by template (numbers replaced by `#`) with an example, the unparsed rest and owners
  (mod ids, unique names, `node name (ascendancy) #id`).
- Default source is `Data/ModCache.lua` (what users see, ~5 s). `--fresh` clears the cache and re-parses
  (~15 s): use it while editing `ModParser.lua`, before regenerating the cache.

Categories:

| Category | Data |
|---|---|
| `affix:Item` | `data.itemMods.Item` (ModItem.lua) with a spawn weight: what rolls and crafts on items |
| `affix:ItemNoWeight` | ModItem.lua without spawn weight: essence-only, hand wraps, special crafts |
| `affix:Corruption`, `affix:Desecrated`, `affix:Jewel`, `affix:Flask`, `affix:Charm` | ModCorrupted, ModVeiled, ModJewel, ModFlask, ModCharm |
| `affix:Runes` | runes, soul cores, talismans, idols per slot (ModRunes.lua) |
| `unique` | all unique items, every variant line (`data.uniques`) |
| `tree:Normal`, `tree:Notable`, `tree:Keystone`, `tree:ascendancy` | passive tree 1_0 (ascendancy nodes separately) |

## Coverage (2026-12-13)

Lines not supported (partial + unsupported) at the base commit 3abb84c9, after the first parser batch and after
the second, and the triage of what is left (in lines):

| Category | Lines | Base | Batch 1 | Batch 2 | Mechanic | No effect | Data |
|---|---|---|---|---|---|---|---|
| affix:Item | 1830 | 65 (3.6%) | 50 (2.7%) | 50 (2.7%) | 26 | 24 | 0 |
| affix:ItemNoWeight | 1197 | 145 (12.1%) | 142 (11.9%) | 76 (6.3%) | 55 | 21 | 0 |
| affix:Corruption | 127 | 4 (3.1%) | 3 (2.4%) | 3 (2.4%) | 0 | 3 | 0 |
| affix:Desecrated | 489 | 87 (17.8%) | 72 (14.7%) | 70 (14.3%) | 64 | 6 | 0 |
| affix:Jewel | 402 | 28 (7.0%) | 25 (6.2%) | 25 (6.2%) | 23 | 2 | 0 |
| affix:Flask | 98 | 24 (24.5%) | 24 (24.5%) | 24 (24.5%) | 21 | 3 | 0 |
| affix:Charm | 51 | 25 (49.0%) | 25 (49.0%) | 25 (49.0%) | 22 | 3 | 0 |
| affix:Runes | 729 | 165 (22.6%) | 161 (22.1%) | 160 (21.9%) | 99 | 61 | 0 |
| unique | 3537 | 398 (11.3%) | 389 (11.0%) | 382 (10.8%) | 283 | 93 | 6 |
| tree:Normal | 3848 | 287 (7.5%) | 272 (7.1%) | 270 (7.0%) | 210 | 60 | 0 |
| tree:Notable | 1954 | 380 (19.4%) | 369 (18.9%) | 365 (18.7%) | 279 | 86 | 0 |
| tree:Keystone | 87 | 25 (28.7%) | 25 (28.7%) | 24 (27.6%) | 23 | 1 | 0 |
| tree:ascendancy | 655 | 174 (26.6%) | 170 (26.0%) | 168 (25.6%) | 137 | 31 | 0 |

Uniques with at least one unsupported line: 204 of 443 at the base, 201 after batch 1, 197 after batch 2.
All categories: 1808 → 1728 → 1643 of 15005 lines. Nothing is left untriaged and no verified parser-only gap
remains; the "Sinister Jewel Socket" tree node (`tree:Socket`) is the one extra line counted as no effect.

The first batch (commit "ModParser: parse mod wordings whose stats PoB already calculates") added patterns
for: mana cost efficiency of spells / channelling skills / skills used by totems, cost efficiency of totem
skills, "Stun and Ailment Threshold" (Stone runes), Surpassing chance to Pierce, "increased chance to Poison /
inflict Bleeding", maximum elemental resistances, damage with Shield Skills, "Lightning Skills Chain +N times",
chance to Chain, "Projectile Attacks have", "Hits with this Weapon" (local penetration), "Non-Channelling
Skills deal", "Critical Hits Impale", Impale Magnitude, maximum Impales on targets, Trap Limit, "per 1% Capped
Chaos Resistance", "Invocation Spells have". ModCache diff: 47 entries better, 0 worse.

The second batch:
- "Has +N to Evasion Rating / maximum Energy Shield / maximum Runic Ward per 2 player levels" (66 hand wrap
  lines): `EvasionPerLevel` / `EnergyShieldPerLevel` / `WardPerLevel` with the value divided by the level step;
  `Item.lua` already scales these local per-level defences by the item's increases and quality, and
  `GetArmourDataValue(name, level)` rounds the total (so +1 per 2 levels at level 51 gives 26, the game may
  give 25).
- "X% of Physical Damage prevented Recouped as Life / Energy Shield / Mana": new mods
  `PhysicalDamageMitigated{Life,EnergyShield,Mana}Recoup`, wired into the existing recoup in `CalcDefence.lua`
  (same 8 s / 4 s duration and recovery-rate scaling as other recoup, applied to the physical damage armour
  prevented, `totalPhysicalDamageMitigated`). Scarred Faith's "... per monster Power" stays unsupported.
- "Projectiles from Spells Chain +N times", "Convert X% of Fire Damage with Mace Skills to Cold Damage",
  "Critical Hits with Spells apply N Stacks of Critical Weakness" (the same `ApplyCriticalWeakness` flag as the
  other Critical Weakness wordings), "Projectiles Pierce all Ignited enemies", "Hits ignore Physical Damage
  Reduction of Pinned Enemy Monsters", "X% chance for Projectiles to Pierce Enemies within 3m distance of you"
  (config "Is the enemy at Close Range?"), "+1% to Maximum Resistances of each Elemental Damage Type you have
  been Hit with Recently" (the per-element "Hit by ... Recently" config), "per N Energy Shield / Armour and
  Evasion on Equipped Body Armour", "if you have Dodge Rolled Recently", Pain Attunement's "for 8 seconds when
  you are Hit by an Enemy" (as "Been Hit Recently").
- ModCache diff: 26 entries better, 0 worse; 15 stale multi-line combination entries dropped.

## What is left

Most of the remaining lines are not a parser problem: PoB has no calculation for the mechanic, or the line
cannot change PoB's numbers. Triage is keyword based (`TRIAGE_RULES` in `pob2ai/mod_support.py`, first
match wins) and is a guide for picking work; check the calculation code before writing a pattern.

**(a) Parser only**: none verified after batch 2. Add new candidates as `parser` rules once checked against the
calculation code.

**(b) Missing mechanic** (1242 lines): unique and ascendancy specifics 119, allies/minions/flask and charm details
75, ailment/weapon specifics (Aggravate, Jagged Ground, Corrupted Blood, Splash...) 73, flask/charm effect
timers 68, rule-changing mods 62, Fissures/Aftershocks 58, Archon 48, Glory 47, recoup speed/Guard/jewel radius
43, Elemental Infusions 42, projectile count chances 40, Parry/active Block 40, Shades 38, Armour Break 32,
Hazards/Traps 31, Boosted skills 28, Fragment skills 25, granted/triggered skills 22, Ambushing skills 22,
Combo 21, Impale extraction 21, Puppet Master/Command 20, consuming charges/ailments/Heat 19, Remnants 18,
Sand Disks/Tempests 17; smaller groups: Deflection details, monster Power, Energy Shield recharge rules,
Pin, leech details, Sacrifice, distance conditions, Banners, missing-resource scaling, Rage, Final Strikes.
Worth a closer look because a small calculation change would cover several lines:
- per-element area penalties ("Fire/Cold/Lightning Resistance is unaffected by Area Penalties", 3 rings):
  `CalcSetup.lua` applies `resistancePenalty` to all three resistances; a flag per element would do.
- "Defend with X% of Armour against Critical Hits / Projectile Attacks / Hits from Enemies further than 6m"
  (3 notables): `ArmourDefense` exists but is not conditional on the kind of hit.
- "Gain Armour / Energy Shield equal to X% of total Strength Requirements of equipped ..." : the existing pattern
  uses `StrRequirementsOn*` stats that nothing computes, so even the parsed wording adds nothing.
- Keeper of the Arc: "Take X% less Damage from Hits / over time" "Alternating every 5 seconds" (needs a config
  condition).
Darkness ("+3 to Maximum Darkness" on 1_0 tree nodes) is deliberately kept apart from Nightguard upstream
(`TestDefence_spec.lua`: "reserves Nightguard ... independently of Darkness"), so it needs its own mechanic,
not a parser alias.

**(c) No calculation effect** (395 lines): on-event gain or recovery 90, enemy control and utility (maim, hinder,
blind, slow, daze, pin...) 84, charge generation (charges are set in the config) 52, crafting/socketing
behaviour 35, pickup range 27, utility/requirements/stun 22, charm use triggers and item/tree restrictions 22,
loot/experience/fishing 20, on-kill and multi-target effects 14, removing ailments/charges on use 13,
ascendancy choice nodes 13. Upstream parses some such lines into dummy mods (e.g. `LootRarity`); doing that for
the rest would only hide the "Not supported" marker, so it is left for a decision upstream.

**(d) Broken data** (6 lines, uniques): a mod id instead of text (`UniqueColdDamageOnWeapon1` on Taryn's Shiver,
`UniqueCriticalsCannotConsumeImpale1`, `UniqueEnemiesInPresenceMonsterPower1`, `UniqueMaximumValour1`,
`UniqueValourAlwaysMaximum1`) and Prism of Belief's generated "+(1-3) to Level of all Soul Crystal:  Skills"
variant (a gem name with a placeholder). These are fixes in `src/Data/Uniques` / the export, not in ModParser.

## Workflow for a parser batch

1. `python -m pob2ai mod-support --category affix --triage untriaged` (or `--triage parser` / `data`) to pick lines;
   check the stat is used in `CalcOffence` / `CalcDefence` / `CalcPerform`.
2. Add the pattern in `src/Modules/ModParser.lua` (see `docs/modSyntax.md`, `docs/addingMods.md`; the file has
   CRLF line endings in the working tree).
3. `python -m pob2ai mod-support --fresh --summary` to see the effect without touching the cache.
4. Regenerate the cache: `cd src && REGENERATE_MOD_CACHE=1 ../luajit/luajit.exe HeadlessWrapper.lua`
   (env as for headless PoB). Compare old and new cache entries: no line that parsed before may change.
5. Add spec cases (`spec/System/TestModParserCoverage_spec.lua`). Without busted, run specs with the pure-Lua
   shim `ai/tests/minibusted.lua` on this commit and on the base commit and compare the failure sets
   (on 3abb84c9 the shim passes 1146 cases and fails 32, mostly tests that need spy/stub or timing; batch 1 kept
   the same 32, batch 2 fixed one of them: upstream's `TestItemParse` "does not scale unscalable base implicits"
   uses the Fists of Stone implicit "Has +3 to Evasion Rating per 2 player levels". `TestSocketables` exits
   with an error in the shim on every commit.)
6. Commit `ModParser.lua`, `ModCache.lua` and the spec together; CI checks that the cache matches.

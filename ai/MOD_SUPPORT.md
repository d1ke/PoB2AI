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

Lines not supported (partial + unsupported), before and after the first parser batch, and the triage of what
is left (in lines):

| Category | Lines | Before (3abb84c9) | After | Mechanic | No effect | Parser | Untriaged |
|---|---|---|---|---|---|---|---|
| affix:Item | 1830 | 65 (3.6%) | 50 (2.7%) | 26 | 24 | 0 | 0 |
| affix:ItemNoWeight | 1197 | 145 (12.1%) | 142 (11.9%) | 54 | 21 | 66 | 1 |
| affix:Corruption | 127 | 4 (3.1%) | 3 (2.4%) | 0 | 3 | 0 | 0 |
| affix:Desecrated | 489 | 87 (17.8%) | 72 (14.7%) | 63 | 6 | 1 | 2 |
| affix:Jewel | 402 | 28 (7.0%) | 25 (6.2%) | 23 | 2 | 0 | 0 |
| affix:Flask | 98 | 24 (24.5%) | 24 (24.5%) | 21 | 3 | 0 | 0 |
| affix:Charm | 51 | 25 (49.0%) | 25 (49.0%) | 22 | 3 | 0 | 0 |
| affix:Runes | 729 | 165 (22.6%) | 161 (22.1%) | 82 | 58 | 1 | 20 |
| unique | 3537 | 398 (11.3%) | 389 (11.0%) | 237 | 68 | 2 | 82 |
| tree:Normal | 3848 | 287 (7.5%) | 272 (7.1%) | 207 | 60 | 0 | 5 |
| tree:Notable | 1954 | 380 (19.4%) | 369 (18.9%) | 252 | 74 | 1 | 42 |
| tree:Keystone | 87 | 25 (28.7%) | 25 (28.7%) | 18 | 1 | 1 | 5 |
| tree:ascendancy | 655 | 174 (26.6%) | 170 (26.0%) | 120 | 28 | 0 | 22 |

Uniques with at least one unsupported line: 204 of 443 before, 201 after. All categories: 1808 → 1728 lines.

The first batch (commit "ModParser: parse mod wordings whose stats PoB already calculates") added patterns
for: mana cost efficiency of spells / channelling skills / skills used by totems, cost efficiency of totem
skills, "Stun and Ailment Threshold" (Stone runes), Surpassing chance to Pierce, "increased chance to Poison /
inflict Bleeding", maximum elemental resistances, damage with Shield Skills, "Lightning Skills Chain +N times",
chance to Chain, "Projectile Attacks have", "Hits with this Weapon" (local penetration), "Non-Channelling
Skills deal", "Critical Hits Impale", Impale Magnitude, maximum Impales on targets, Trap Limit, "per 1% Capped
Chaos Resistance", "Invocation Spells have". No previously parsed line changed (ModCache diff: 47 entries
better, 0 worse). Spec cases: `spec/System/TestModParserCoverage_spec.lua`.

## What is left

Most of the remaining lines are not a parser problem: PoB has no calculation for the mechanic, or the line
cannot change PoB's numbers. Triage is keyword based (`TRIAGE_RULES` in `pob2ai/mod_support.py`, first
match wins) and is a guide for picking work; check the calculation code before writing a pattern.

**(a) Parser only** (stat exists, wording missing) — candidates for the next batch:
- "Has +1 to Evasion Rating / maximum Energy Shield per 2 player levels" (66 hand wrap mods): needs a local
  per-level defence pattern that `Item.lua` treats as local.
- "X% of Physical Damage prevented Recouped as Life / Energy Shield": `PhysicalDamageMitigated*PseudoRecoup`
  exists in CalcDefence.
- Not verified yet, worth a look: "Gain X% of Damage as Extra Physical Damage per ten percent missing Mana",
  "Take X% less Damage from Hits" under "Alternating every 5 seconds" (needs a config condition),
  "(15-30)% chance for Spell Damage with Critical Hits to be Lucky".

**(b) Missing mechanic** (lines): unique and ascendancy specifics 91, allies/minions/flask and charm details 89,
rule-changing mods 76, ailment/weapon specifics (Aggravate, Jagged Ground, Corrupted Blood, Splash...) 74,
flask/charm effect timers 67, Fissures/Aftershocks 58, Glory 49, Archon 48, recoup speed/Guard/jewel radius
43, Elemental Infusions 42, projectile count chances 40, Parry/active Block 40, Shades 38, Hazards/Traps 32,
Armour Break 28, Boosted skills 28, Fragment skills 25, Impale extraction 22, Ambushing skills 22, Combo 21,
Puppet Master/Command 20, granted/triggered skills 20, Remnants 18, Sand Disks/Tempests 17.
Darkness ("+3 to Maximum Darkness" on 1_0 tree nodes) is deliberately kept apart from Nightguard upstream
(`TestDefence_spec.lua`: "reserves Nightguard ... independently of Darkness"), so it needs its own mechanic,
not a parser alias.

**(c) No calculation effect** (lines): on-event gain or recovery 93, enemy control and utility (maim, hinder,
blind, slow, daze, pin...) 85, charge generation (charges are set in the config) 52, crafting/socketing
behaviour 35, pickup range 27, stun utility and requirements 24, loot/experience/fishing 20, ascendancy choice
nodes 12. Upstream parses some such lines into dummy mods (e.g. `LootRarity`); doing that for the rest would
only hide the "Not supported" marker, so it is left for a decision upstream.

## Workflow for a parser batch

1. `python -m pob2ai mod-support --category affix --triage untriaged` (or `--triage parser`) to pick lines;
   check the stat is used in `CalcOffence` / `CalcDefence` / `CalcPerform`.
2. Add the pattern in `src/Modules/ModParser.lua` (see `docs/modSyntax.md`, `docs/addingMods.md`; the file has
   CRLF line endings in the working tree).
3. `python -m pob2ai mod-support --fresh --summary` to see the effect without touching the cache.
4. Regenerate the cache: `cd src && REGENERATE_MOD_CACHE=1 ../luajit/luajit.exe HeadlessWrapper.lua`
   (env as for headless PoB). Compare old and new cache entries: no line that parsed before may change.
5. Add spec cases (`spec/System/TestModParserCoverage_spec.lua`). Without busted, run specs with the pure-Lua
   shim `ai/tests/minibusted.lua` on this commit and on the base commit and compare the failure sets
   (on 3abb84c9 the shim passes 1146 cases and fails 32, mostly tests that need spy/stub or timing; this branch: 1169 / 32, same failures).
6. Commit `ModParser.lua`, `ModCache.lua` and the spec together; CI checks that the cache matches.

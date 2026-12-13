# PoB vs the game: where the numbers differ and why

Advice is only as good as PoB's numbers for the player's build. This page records every case where PoB and
the game were compared: what differed, why, and what to do about it. **Add a section whenever a new
comparison is made**, including the ones that matched. Note the date, the evidence and what is still open.

## How to compare

1. Ask the player for in-game screenshots of the skill window: the Skills panel shows the skill, and each
   tab shows one part, e.g. Shred / Ice Fragments and Normal Strikes / Fast Strikes / Final Strike. Keep the
   originals in `ai/local/screenshots/<topic>_<date>/`, which is git-ignored.
2. Make sure the PoB build is current. The import date matters, because gem levels and items change as
   the character levels. Tick the quests, and set the enemy as described in [Enemy](#enemy-the-default-is-a-pinnacle-boss).
3. Run `PobEngine.skill_breakdown(group)`, which is also the MCP tool `skill_breakdown`. It gives each skill
   and stat set of the group: DPS, average hit, speed, and the main hand damage range by type. Those are the
   same rows as in the game window.
4. Compare the ranges first. They don't depend on the enemy. Then compare the DPS. The game's DPS ignores the
   enemy, so compare it with PoB against a normal enemy of the character's level.

## Findings

### Enemy: the default is a pinnacle boss
*2026-12-13, Druid/Shaman level 29, Shred. Evidence: screenshots `shred_fire_attunement_vs_crescendo_2026-12-13`.*

- **What differed:** PoB showed Shred Normal Strikes at 95 DPS. The game showed 417 DPS.
- **Cause:** PoB's "Is the enemy a Boss?" defaults to Guardian/Pinnacle (`enemyIsBoss = "Pinnacle"`), and an
  import doesn't change it.
  - That enemy is at least level 82, with pinnacle armour and resistances.
  - Its armour cut Shred's physical hit to 25%, because the effective DPS modifier for Physical was 0.250.
- **Side effect:** the skewed physical damage made elemental supports look far better than they are.
  - Fire Attunement + Elemental Penetration was shown as +61% DPS. Against a normal enemy it is about +17%.
- **Fix:** for a campaign character, set `enemyIsBoss = "None"`. The enemy level then follows the character
  level. Use a boss setting only when asked about bosses.
- **After the fix, PoB vs the game, DPS, with Elemental Penetration in the first slot:**

| Shred part | PoB with Crescendo I | Game | PoB with Fire Attunement | Game |
|---|---|---|---|---|
| Normal Strikes | 421 | 417 | 493 | 492 |
| Fast Strikes | 485 | 492 | 574 | 581 |
| Final Strike | 289 | 281 | 341 | 332 |

### Ratios between variants depend on the enemy too
*2026-12-13, Druid/Shaman level 29, Shred, compared with Life Leech I + Crescendo I.*

- The enemy setting changes the order of the variants, not only the size of the numbers. Changes in combined DPS:

| Variant | Pinnacle (PoB default) | Standard Boss | No boss |
|---|---|---|---|
| Fire Attunement + Elemental Penetration | +61% | +28% | +20% |
| Ambrosia I + Elemental Penetration | +64% | +27% | +18% |
| Fire Attunement instead of Crescendo | +26% | +15% | +20% |
| Ambrosia I instead of Crescendo | +27% | +14% | +18% |
| Elemental Penetration instead of Crescendo | +21% | +7% | 0% |

- **Penetration:**
  - PoB gives normal enemies of this level 0% elemental resistance, so penetration is worth nothing against them.
  - A Standard Boss at level 29 has 30% resistance (effective multiplier 0.7).
  - Pinnacle bosses have far more.
- **Ambrosia and Fire Attunement swap places** between the pinnacle and the normal enemy.
- **Agreement with the game:** with the right enemy, PoB gave Fire Attunement in place of Crescendo +17–20%,
  and the game showed +18%.
- **Rule:**
  - Before ranking or proposing, set the enemy the player actually fights: no boss for clearing the
    campaign, Standard Boss for act bosses.
  - Show both when the choice involves penetration or resistance.
  - Compare tab proposals made with the wrong enemy are wrong in order as well as in size.

### The in-game skill window ignores the enemy
*2026-12-13.*

- The DPS in the skill window is a sheet number: there is no enemy armour or resistance in it.
- Penetration is listed in the window, for example "Fire Resistance Penetration 30%", but it doesn't change
  the window's DPS.
- PoB's DPS always includes an enemy. The damage ranges ("Main Hand Physical damage 80–136") are before the
  enemy in both, so compare them first.

### Gem levels: the game shows the effective level
*2026-12-13.*

- The Skills panel shows the level after +levels from items. For example, Shred "Level: 10" is gem 8 plus 2.
- PoB's `summary` shows the gem's own level, and `skill_breakdown` shows the effective one.
- These matched for Shred 10, Cross Slash 9 and Shockwave Totem 6.
- Lunar Assault and Pounce were 8 in PoB but 10 in the game, because the PoB build was imported before
  those gems levelled.

### Crescendo is not calculated by PoB
*2026-12-13.*

- Crescendo I has a single stat, `repeat_last_step_of_combo_attack`, which has no stat map in PoB. Its
  delta is always 0, so removing it looks free.
- In the game it adds "Can be performed twice in succession" to Final Strike.
- Final Strike has a bigger hit than the other strikes but lower DPS: 281 against 417 for Normal Strikes and
  492 for Fast Strikes. Repeating it gives bigger hits, not more damage per second.
- Its real value is burst and area, which the DPS metric can't show.
- Don't present Crescendo as useless, and don't present its removal as pure gain.

### Fire Attunement: PoB matches the game
*2026-12-13, Shred with Elemental Penetration, Fire Attunement in place of Crescendo I.*

- **What it does:** Fire Attunement makes the skill gain 25% of its damage as extra fire damage
  (`non_skill_base_all_damage_%_to_gain_as_fire`). It also deals 50% less cold and lightning damage.
- **Shred hits:**
  - The game shows +18% on every part, for example Normal Strikes 417 to 492.
  - PoB shows +17%.
  - The gain isn't the full +25%: the extra fire is based on physical damage only (about 37.5% of physical with
    the existing 12.5%), and the cold part of the hit is halved.
- **Ice Fragments,** the cold projectiles Shred triggers on frozen enemies:
  - The average hit drops from 147 to 116 in the game (−22%) and from 173 to 140 DPS in PoB (−19%).
  - Shred itself never freezes, so how much this matters depends on what else freezes the enemy.
- **Cold Attunement instead,** in PoB only and not checked in the game:
  - Shred's hits come out about the same: Normal Strikes 488 against 493 with Fire Attunement.
    - This build's Shred already deals a little more fire than cold (12–20 against 9–15).
    - So halving fire costs slightly more than halving cold.
  - The real difference is ignite: chance 38% and 15 DPS with Fire Attunement, against 6% and 1.6 DPS with
    Cold Attunement. That makes Fire about 3–4% ahead in total.
  - Ice Fragments go the other way: 203 DPS with Cold Attunement against 140 with Fire and 173 with Crescendo.
    So Cold Attunement wins when enemies are often frozen.
  - To verify, take a screenshot of the Shred window with Cold Attunement.

### Shred is a skill granted by an item, PoB models it as a gem
*2026-12-13, as the user pointed out.*

- In 1.0, Shred comes from the Druid's talisman. The import puts it into a socket group as a level 8 gem.
  - Level 8 is the skill level for a talisman of item level 26.
  - The game shows "Level: 10", which includes +2 to skill levels from other items.
- PoB's data still lists it as a skill gem (`SkillGemWolfShred`), so it looks like a gem that a Jeweller's Orb
  could upgrade. That is wrong.
- **Sockets of a skill from an item** follow the skill's own level, and "+N to level" does not count:

| Skill level | Support sockets | Talisman item level |
|---|---|---|
| 10 | 3 | 36 or more |
| 15 | 4 | 62 or more |
| 20 | 5 | 80 or more |

- A Lesser Jeweller's Orb can't add a third socket to this Shred; the user confirmed it in the game.
- Data: `pob2ai/data/support_sockets.json` and `gamedata.granted_skill_sockets`.

### Open: physical about 7% lower in PoB, elemental higher
*2026-12-13. To check after re-importing the character.*

- With Crescendo, Normal Strikes damage ranges:

| Damage type | PoB | Game |
|---|---|---|
| Physical | 74–126 | 80–136 |
| Fire | 12–20 | 10–16 |
| Cold | 9–15 | 7–11 |
| Lightning | 2–3 | none |

- The total DPS still agrees within 1%.
- **Consequence:** PoB gives Shred 1–3 lightning damage, while the game shows none.
  - Because of it, `rank_supports` puts Living Lightning I (+15%) first for Shred and Cross Slash.
  - Living Lightning only triggers on lightning damage, so in the game it would likely do nothing.
  - Don't recommend lightning-triggered supports until this difference is resolved.
- Likely cause: the PoB build is older than the screenshots, since the gem levels already differ.
  Re-import, then compare again before suspecting PoB's formulas.

### Unverified: list DPS of a skill with several parts
*2026-12-13.*

- The Skills panel lists Cross Slash at 360 DPS.
- PoB shows the Cross Slash part at 115 and the Shockwave part at 247. Their sum is 362.
- For Shred, the list value of 492 equals one part, Normal Strikes. So it is not clear yet what the list shows.
  Check it with a screenshot of the Cross Slash window.

## Game facts confirmed along the way

- **Support gem capacity by colour** is attribute / 5, rounded down. The game showed Str (5/10), Dex (2/9) and
  Int (4/8) at Str 53, Dex 45 and Int 40. The advisor does not check this limit yet.
- **Same support in two skills:** `rank_supports` marks such a gem with `usedElsewhere`. The game rule that
  one support gem can be socketed in only one skill is assumed and not yet confirmed. Confirm it before
  relying on it.

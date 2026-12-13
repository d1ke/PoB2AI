# pob2ai

Python bridge to the Path of Building (PoE2) calculation engine, for AI agents and scripts.

PoB runs as one long-lived headless process (`pob2ai/lua/server.lua`) that keeps a build in
memory and answers JSON requests over stdin/stdout. Startup costs ~2 s once; each
"what if" calculation then takes milliseconds.

## Setup (Windows)

```powershell
winget install DEVCOM.LuaJIT
cd ai
python -m pob2ai setup      # creates ../luajit/ with a LuaJIT that runs on PoB's lua51.dll
python -m pob2ai info
```

No third-party Python packages are needed (Python 3.10+). Optional: `pip install -e ai`
gives a `pob2ai` command.

## Python

```python
from pob2ai import PobEngine

with PobEngine() as pob:
    pob.load_build(code=open("build.txt").read())    # or xml=..., path=...
    pob.stats(["CombinedDPS", "Life", "TotalEHP"])
    pob.what_if([
        {"label": "ring", "item": {"raw": ring_text, "slot": "Ring 1"}},
        {"label": "notable", "add_nodes": ["Heavy Blade"]},   # includes the travel path
        {"label": "respec", "remove_nodes": [12345]},
    ])
    rings = pob.search_uniques(item_type="Ring", raw=True)
```

## CLI

All commands print JSON. `BUILD` is a path to an `.xml` or build-code file, `-` for stdin,
or the build code itself.

```powershell
python -m pob2ai summary BUILD
python -m pob2ai stats BUILD --fields CombinedDPS,Life
python -m pob2ai what-if BUILD --item ring.txt --slot "Ring 2" --add-node "Notable Name"
python -m pob2ai uniques --type Ring --query "life"
python -m pob2ai nodes BUILD --type Notable --reachable
python -m pob2ai decode CODE > build.xml
python -m pob2ai encode build.xml
python -m pob2ai mod-support --summary        # which mod lines PoB cannot parse (see MOD_SUPPORT.md)
```

## Suggestions in the PoB window

The fork's `src/Launch.lua` loads `pob2ai/lua/gui_bridge.lua` into a running Path of Building window:
a local TCP bridge (127.0.0.1, token in `ai/.gui_bridge.json`, log in `ai/.gui_bridge.log`).
The open build belongs to the user, so through the bridge an agent can only read it, run `what_if`
and add comparison builds. Changes are made in a headless engine and shown in the Compare tab:

```python
from pob2ai import PobEngine, propose_to_gui

gui = PobEngine.connect_gui()
propose_to_gui(gui, "Original Sin instead of Ring 1", [{"item": {"raw": ring_text, "slot": "Ring 1"}}])
gui.close()
```

```powershell
python -m pob2ai gui-info
python -m pob2ai propose --label "better ring" --item ring.txt --slot "Ring 1"
python -m pob2ai compare-clear      # removes only "AI: ..." comparisons
```

## Prices

`pob2ai.market.Market` reads poe.ninja's PoE2 economy data (current softcore league, cached for
30 minutes in `ai/local/cache/market/`). Prices are in Divine Orbs plus the Exalted equivalent.
Uniques and exchange items (currency, essences, runes, omens...) are priced; rare items are not.

```powershell
python -m pob2ai price "Astramentis" "Exalted Orb"
python -m pob2ai advise-uniques build.xml --metric CombinedDPS --budget 2
```

## Tests

```powershell
cd ai
python -m unittest discover -s tests -v
```

Engine tests are skipped when no compatible LuaJIT is available.

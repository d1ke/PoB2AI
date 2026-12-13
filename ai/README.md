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
gives a `pob2ai` command; `pip install -e "ai[mcp]"` adds the MCP server (see [MCP](#mcp)).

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

## MCP

`pob2ai.mcp_server` exposes the library as an [MCP](https://modelcontextprotocol.io) server, so any MCP client
(Claude Code, Claude Desktop, Cursor, other agents) can use it. It is a thin optional layer: the tools are the
methods of `pob2ai.toolbox.Toolbox` (dependency-free), and only `mcp_server.py` needs the official MCP Python SDK
(`mcp` 2.x, the `mcp` extra). One server process keeps one headless PoB engine with a *working build* (started on
the first call, ~2 s; later calls take milliseconds) and connects to the PoB window on demand. Every stdio
client starts its own server process, hence its own engine (~0.4-0.6 GB of RAM) and working build.

### Install (once, in the main checkout)

```powershell
cd C:\Users\User\Projects\PoB2AI\ai
python -m pob2ai setup                        # LuaJIT for the engine, if not done yet
python -m venv .venv                          # git-ignored
.venv\Scripts\python -m pip install -e ".[mcp]"
```

The server is then `C:\Users\User\Projects\PoB2AI\ai\.venv\Scripts\pob2ai-mcp.exe`
(same as `.venv\Scripts\python.exe -m pob2ai.mcp_server`); it talks MCP over stdio.

### Connect

Claude Code (all projects; use `--scope project` to write a `.mcp.json` into the current project instead):

```powershell
claude mcp add pob2ai --scope user -- C:\Users\User\Projects\PoB2AI\ai\.venv\Scripts\pob2ai-mcp.exe
```

Or a project `.mcp.json` (Claude Code) / `.cursor/mcp.json` (Cursor) / Claude Desktop's
`claude_desktop_config.json` (Settings → Developer → Edit Config; usually `%APPDATA%\Claude\`), all the same shape:

```json
{
  "mcpServers": {
    "pob2ai": {
      "command": "C:\\Users\\User\\Projects\\PoB2AI\\ai\\.venv\\Scripts\\pob2ai-mcp.exe",
      "args": []
    }
  }
}
```

Restart Claude Desktop after editing its config. Optional `"env"`: `POB2AI_LEAGUE` (price league),
`POB2AI_GUI_INFO` (bridge file of another PoB checkout), `POB2AI_LUAJIT`, `POB2AI_REPO`.

HTTP instead of stdio (for clients that only speak HTTP; loopback only, no authentication):

```powershell
.venv\Scripts\pob2ai-mcp.exe --transport streamable-http --port 8765
claude mcp add --transport http pob2ai http://127.0.0.1:8765/mcp
```

### Tools

| Group | Tools |
|---|---|
| Working build | `load_build` (build code / XML / file / `from_window`), `new_build`, `summary`, `stats`, `get_config`, `set_config`, `what_if`, `apply_changes`, `export_build`, `search_uniques`, `find_nodes` |
| Advice | `rank_uniques` (prices, budget, gain per divine), `rank_nodes`, `rank_supports`, `best_support_set` (`max_uncut_tier`: by default the tiers that drop at the build's level, for the first character in a league; 5 for later characters; `any`), `rank_affixes` |
| Market, crafting | `price`, `rates`, `exalt_odds` (orb, omen side, targets, expected gain, cost per hit) |
| PoB window | `gui_info`, `gui_open_build`, `gui_propose`, `gui_propose_batch`, `gui_compare_list`, `gui_compare_remove`, `gui_compare_clear`, `gui_compare_show` (switch the window to a Compare sub-tab / entry), `gui_screenshot` (JPEG as MCP image content), `gui_text_width` (pixel widths of texts in PoB's font, to check label layout) |

Items can be given as raw text or by unique name (`{"unique": "Andvarius", "slot": "Ring 1"}`). Changes
(`apply_changes`, proposals) use the `apply_change` format: `level`, `item`, `add_nodes`, `remove_nodes`, `skill`,
`gem`, `add_mod`, `main_skill`. Results are compact JSON (numbers to 6 significant digits, no raw item text unless
asked). The server's instructions tell the agent the rules: the window's open build is the user's (it is never
edited; suggestions go to the Compare tab with the standard `AI [price ex] +X% DPS; +Y% EHP; comment` label
(column-aligned), English
ASCII comments, `expect_class`/`expect_level` guards), `discard_unsaved` only with the user's consent, supports
outside the gem cutting window are not suggested, and Exalted odds carry the poe2db.tw attribution.

## Tests

```powershell
cd ai
python -m unittest discover -s tests -v
.venv\Scripts\python -m unittest discover -s tests      # with the MCP SDK: also the MCP tests
```

Engine tests are skipped when no compatible LuaJIT is available; MCP tests when the SDK is not installed.

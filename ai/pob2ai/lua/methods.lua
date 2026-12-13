-- PoB2AI engine methods, shared by the headless server (server.lua, stdio)
-- and the in-GUI bridge (gui_bridge.lua, TCP).
--
-- Usage: local engine = dofile(".../methods.lua")(ctx)
--   ctx.mode      "headless" | "gui"
--   ctx.getBuild  function() -> build mode object or nil (GUI: nil when no build is open)
--   ctx.recalc    function(build) -> recalculate outputs (headless: synchronously)
--   engine.dispatch(request) -> response table ({id, result} or {id, error})

-- Folder of this file, for loading sibling modules
local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "../ai/pob2ai/lua/"

return function(ctx)

local dkjson = require("dkjson")

-- The build being worked on; refreshed from ctx.getBuild() before every request
local build

-- ---------------------------------------------------------------------------
-- Helpers
-- ---------------------------------------------------------------------------
local function stripColors(s)
	if type(s) ~= "string" then return s end
	return (s:gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

-- Tables that must encode as JSON objects even when empty (dkjson would emit [])
local objectMeta = { __jsontype = "object" }
local function object(t)
	return setmetatable(t or { }, objectMeta)
end

-- JSON cannot represent inf/nan
local function num(v)
	if type(v) ~= "number" then return v end
	if v ~= v then return nil end
	if v == math.huge then return 1e308 end
	if v == -math.huge then return -1e308 end
	return v
end

local function recalc()
	ctx.recalc(build)
end

-- Default stat set: PoB's own comparison stats plus resistances and a few extras
local defaultStatFields = { }
do
	local seen = { }
	local function add(stat)
		if stat and not seen[stat] then
			seen[stat] = true
			defaultStatFields[#defaultStatFields + 1] = stat
		end
	end
	for _, entry in ipairs(data.powerStatList) do
		add(entry.stat)
	end
	for _, stat in ipairs({ "AverageHit", "CritChance", "CritMultiplier", "HitChance",
		"LifeUnreserved", "ManaUnreserved", "SpiritUnreserved",
		"FireResist", "ColdResist", "LightningResist", "ChaosResist",
		"FireResistOverCap", "ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap",
		"BlockChance", "SpellBlockChance", "MovementSpeedMod", "TotalDotDPS" }) do
		add(stat)
	end
end

local function pickStats(output, fields)
	local result = object()
	if fields == "all" then
		for k, v in pairs(output) do
			if type(v) == "number" or type(v) == "boolean" or type(v) == "string" then
				result[k] = num(v)
			end
		end
		return result
	end
	for _, field in ipairs(fields or defaultStatFields) do
		local v = output[field]
		if type(v) == "number" or type(v) == "boolean" or type(v) == "string" then
			result[field] = num(v)
		end
	end
	return result
end

local function diffStats(base, new)
	local delta = object()
	for k, v in pairs(new) do
		local b = base[k]
		if type(v) == "number" and type(b) == "number" and v ~= b then
			delta[k] = num(v - b)
		end
	end
	return delta
end

local function sortedKeys(t)
	local keys = { }
	for k in pairs(t) do keys[#keys + 1] = k end
	table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
	return keys
end

local function itemSummary(item, withRaw)
	if not item then return nil end
	local function lines(list)
		local out = { }
		for _, ml in ipairs(list or { }) do
			out[#out + 1] = {
				line = ml.line,
				supported = not ml.extra,
				partial = (ml.extra and ml.modList and #ml.modList > 0) or nil,
			}
		end
		return out
	end
	return {
		id = item.id,
		name = item.name,
		title = item.title,
		baseName = item.baseName,
		type = item.type,
		rarity = item.rarity,
		levelReq = item.requirements and item.requirements.level or nil,
		requirements = item.requirements and object({
			level = item.requirements.level,
			str = (item.requirements.str or 0) > 0 and item.requirements.str or nil,
			dex = (item.requirements.dex or 0) > 0 and item.requirements.dex or nil,
			int = (item.requirements.int or 0) > 0 and item.requirements.int or nil,
		}) or nil,
		implicits = lines(item.implicitModLines),
		explicits = lines(item.explicitModLines),
		enchants = lines(item.enchantModLines),
		runes = lines(item.runeModLines),
		corrupted = item.corrupted or nil,
		raw = withRaw and item:BuildRaw() or nil,
	}
end

-- normalise: apply PoB's default quality (as the UI does for crafted items); off by default so
-- items pasted from the game keep their real quality
local function newItem(raw, normalise)
	if type(raw) ~= "string" or raw == "" then
		error("item raw text is required")
	end
	local item = new("Item"):Item(raw)
	if not item.base then
		error("could not recognise item base: " .. (raw:match("[^\n]+\n([^\n]+)") or raw))
	end
	if normalise then
		item:NormaliseQuality()
		item:BuildModList()
	end
	return item
end

-- Resolve a node by numeric id or by (case-insensitive) display name
local function findNode(ref)
	local nodes = build.spec.nodes
	if type(ref) == "number" or (type(ref) == "string" and ref:match("^%d+$")) then
		local node = nodes[tonumber(ref)]
		if node then return node end
		error("unknown passive node id: " .. tostring(ref))
	end
	local lower = tostring(ref):lower()
	local matches = { }
	for _, node in pairs(nodes) do
		if node.dn and node.dn:lower() == lower then
			matches[#matches + 1] = node
		end
	end
	if #matches == 0 then
		error("unknown passive node: " .. tostring(ref))
	end
	-- Prefer the reachable / cheapest copy when a name is not unique
	table.sort(matches, function(a, b)
		local pa, pb = a.path and #a.path or math.huge, b.path and #b.path or math.huge
		if a.alloc ~= b.alloc then return a.alloc end
		if pa ~= pb then return pa < pb end
		return a.id < b.id
	end)
	return matches[1]
end

local function nodeSummary(node)
	return {
		id = node.id,
		name = node.dn,
		type = node.type,
		ascendancy = node.ascendancyName,
		allocated = node.alloc or false,
		pathLength = node.path and #node.path or nil,
		stats = node.sd,
		unsupported = (node.unknown or node.extra) or nil,
	}
end


-- ---------------------------------------------------------------------------
-- Methods
-- ---------------------------------------------------------------------------

local methods = { }

function methods.info()
	return {
		mode = ctx.mode,
		pobVersion = launch.versionNumber,
		gameVersion = build and build.targetVersion,
		treeVersion = build and build.spec and build.spec.treeVersion,
		buildOpen = build ~= nil,
		devMode = launch.devMode,
		jit = jit and jit.version,
		defaultStatFields = defaultStatFields,
	}
end

function methods.new_build(params)
	newBuild()
	if params.class then
		local classId = build.spec.tree.classNameMap[params.class]
		if not classId then
			error("unknown class: " .. tostring(params.class))
		end
		build.spec:SelectClass(classId)
		if params.ascendancy then
			local ascendClassId
			for id, ascendClass in pairs(build.spec.tree.classes[classId].classes) do
				if ascendClass.name == params.ascendancy or ascendClass.id == params.ascendancy then
					ascendClassId = id
				end
			end
			if not ascendClassId then
				error("unknown ascendancy for " .. params.class .. ": " .. tostring(params.ascendancy))
			end
			build.spec:SelectAscendClass(ascendClassId)
		end
		build.spec:AddUndoState()
	end
	if params.level then
		methods.set_level(params)
	end
	recalc()
	return methods.summary({})
end

-- Fixes the character level (switches PoB's level estimation from "Auto" to "Manual")
function methods.set_level(params)
	local level = tonumber(params.level)
	if not level then
		error("params.level is required")
	end
	build.characterLevelAutoMode = false
	build.characterLevel = math.max(1, math.min(100, math.floor(level)))
	if build.controls.levelScalingButton then
		build.controls.levelScalingButton.label = "Manual"
	end
	build.controls.characterLevel:SetText(build.characterLevel)
	build.configTab:BuildModList()
	recalc()
	return { level = build.characterLevel }
end

function methods.load_build(params)
	if type(params.xml) ~= "string" then
		error("params.xml is required")
	end
	if GlobalCache and GlobalCache.cachedData then
		wipeGlobalCache()
	end
	loadBuildFromXML(params.xml, params.name or "PoB2AI")
	build = launch.main.modes["BUILD"]
	recalc()
	return methods.summary({})
end

-- Open a build in place of the current one, as PoB's own import does. In the GUI it refuses to replace
-- a build with unsaved changes unless params.discard_unsaved (in dev mode PoB still autosaves the old
-- build, to its file or Builds/~~temp~~.xml; installed PoB does not). The switch happens on the next
-- frame (poll summary/wait_for_build); in headless it is immediate, like load_build.
function methods.open_build(params)
	if type(params.xml) ~= "string" then
		error("params.xml is required")
	end
	if ctx.mode ~= "gui" then
		return methods.load_build(params)
	end
	if build and build.unsaved and not params.discard_unsaved then
		error("the build open in Path of Building has unsaved changes; save it there first (or pass discard_unsaved)")
	end
	launch.main:SetMode("BUILD", false, params.name or "PoB2AI build", params.xml)
	return { opening = true, name = params.name or "PoB2AI build" }
end

function methods.export_build()
	return { xml = build:SaveDB("code") }
end

function methods.summary(params)
	local spec = build.spec
	local groups = { }
	for i, group in ipairs(build.skillsTab.socketGroupList) do
		local gems = { }
		for _, gem in ipairs(group.gemList or { }) do
			gems[#gems + 1] = {
				name = gem.nameSpec,
				level = gem.level,
				quality = gem.quality,
				enabled = gem.enabled,
				support = gem.gemData and gem.gemData.grantedEffect and gem.gemData.grantedEffect.support or false,
			}
		end
		groups[#groups + 1] = {
			index = i,
			label = stripColors(group.displayLabel),
			slot = group.slot,
			enabled = group.enabled,
			includeInFullDPS = group.includeInFullDPS or false,
			main = (i == build.mainSocketGroup),
			gems = gems,
		}
	end
	local items = object()
	for _, slotName in ipairs(sortedKeys(build.itemsTab.slots)) do
		local slot = build.itemsTab.slots[slotName]
		local item = slot.selItemId and build.itemsTab.items[slot.selItemId]
		if item then
			items[slotName] = itemSummary(item, params.raw)
		end
	end
	local keystones, notables, allocated = { }, { }, 0
	for _, node in pairs(spec.allocNodes) do
		allocated = allocated + 1
		if node.type == "Keystone" then
			keystones[#keystones + 1] = node.dn
		elseif node.type == "Notable" then
			notables[#notables + 1] = node.dn
		end
	end
	table.sort(keystones)
	table.sort(notables)
	local pointsUsed, ascendancyPointsUsed = spec:CountAllocNodes()
	return {
		class = spec.curClassName,
		ascendancy = spec.curAscendClassName ~= "None" and spec.curAscendClassName or nil,
		level = build.characterLevel,
		mainSocketGroup = build.mainSocketGroup,
		socketGroups = groups,
		items = items,
		tree = {
			allocatedNodes = allocated,
			keystones = keystones,
			notables = notables,
			pointsUsed = pointsUsed,
			ascendancyPointsUsed = ascendancyPointsUsed,
		},
	}
end

function methods.stats(params)
	return pickStats(build.calcsTab.mainOutput, params.fields)
end

function methods.add_skill(params)
	if type(params.text) ~= "string" then
		error("params.text is required, e.g. \"Fireball 20/0  1\"")
	end
	build.skillsTab:PasteSocketGroup(params.text)
	if params.main then
		build.mainSocketGroup = #build.skillsTab.socketGroupList
	end
	recalc()
	return methods.summary({})
end

function methods.set_main_skill(params)
	local index = tonumber(params.index)
	if not index or not build.skillsTab.socketGroupList[index] then
		error("invalid socket group index: " .. tostring(params.index))
	end
	build.mainSocketGroup = index
	recalc()
	return pickStats(build.calcsTab.mainOutput, params.fields)
end

function methods.equip_item(params)
	local item = newItem(params.raw, params.normalise)
	local slotName = params.slot or item:GetPrimarySlot()
	local slot = build.itemsTab.slots[slotName]
	if not slot then
		error("unknown slot: " .. tostring(slotName))
	end
	if not build.itemsTab:IsItemValidForSlot(item, slotName) then
		error(("item %s is not valid for slot %s"):format(item.name, slotName))
	end
	build.itemsTab:AddItem(item, true)
	slot:SetSelItemId(item.id)
	build.itemsTab:PopulateSlots()
	recalc()
	return { slot = slotName, item = itemSummary(item) }
end

function methods.allocate_nodes(params)
	local allocated = { }
	for _, ref in ipairs(params.nodes or { }) do
		local node = findNode(ref)
		if not node.alloc then
			build.spec:AllocNode(node)
		end
		allocated[#allocated + 1] = nodeSummary(node)
	end
	build.spec:AddUndoState()
	recalc()
	return allocated
end

function methods.deallocate_nodes(params)
	local removed = { }
	for _, ref in ipairs(params.nodes or { }) do
		local node = findNode(ref)
		if node.alloc then
			build.spec:DeallocNode(node)
		end
		removed[#removed + 1] = nodeSummary(node)
	end
	build.spec:AddUndoState()
	recalc()
	return removed
end

-- Evaluate hypothetical changes without modifying the build.
-- params.variants: list of
--   { label = "...", item = { raw = "...", slot = "Ring 1" } }
--   { label = "...", add_nodes = { id|name, ... }, path = true }   -- path: also allocate nodes leading to it
--   { label = "...", remove_nodes = { id|name, ... } }             -- also removes dependent nodes
function methods.what_if(params)
	local fields = params.fields
	local calcFunc, calcBase = build.calcsTab:GetMiscCalculator()
	local base = pickStats(calcBase, fields)
	local results = { }
	for i, variant in ipairs(params.variants or { }) do
		local ok, res = xpcall(function()
			local override = { }
			local info = object()
			if variant.item then
				local item = newItem(variant.item.raw, variant.item.normalise)
				local slotName = variant.item.slot or item:GetPrimarySlot()
				if not build.itemsTab.slots[slotName] then
					error("unknown slot: " .. tostring(slotName))
				end
				if not build.itemsTab:IsItemValidForSlot(item, slotName) then
					error(("item %s is not valid for slot %s"):format(item.name, slotName))
				end
				override.repSlotName = slotName
				override.repItem = item
				local slot = build.itemsTab.slots[slotName]
				local replaced = slot.selItemId and build.itemsTab.items[slot.selItemId]
				info.slot = slotName
				info.item = item.name
				info.replaces = replaced and replaced.name or nil
			end
			if variant.add_nodes then
				override.addNodes = { }
				local cost = 0
				for _, ref in ipairs(variant.add_nodes) do
					local node = findNode(ref)
					if not node.alloc then
						if variant.path ~= false and node.path then
							for _, pathNode in ipairs(node.path) do
								if not override.addNodes[pathNode] then
									override.addNodes[pathNode] = true
									cost = cost + 1
								end
							end
						elseif not override.addNodes[node] then
							override.addNodes[node] = true
							cost = cost + 1
						end
					end
				end
				info.pointsCost = cost
			end
			if variant.remove_nodes then
				override.removeNodes = { }
				local freed = 0
				for _, ref in ipairs(variant.remove_nodes) do
					local node = findNode(ref)
					if node.alloc then
						for _, dep in ipairs(node.depends or { node }) do
							if not override.removeNodes[dep] then
								override.removeNodes[dep] = true
								freed = freed + 1
							end
						end
					end
				end
				info.pointsFreed = freed
			end
			local output = calcFunc(override)
			local stats = pickStats(output, fields)
			return { stats = stats, delta = diffStats(base, stats), info = info }
		end, debug.traceback)
		if ok then
			res.label = variant.label
			results[i] = res
		else
			results[i] = { label = variant.label, error = stripColors(tostring(res)):match("^[^\n]*") }
		end
	end
	return { base = base, variants = results }
end

function methods.search_uniques(params)
	local query = params.query and params.query:lower()
	local typeFilter = params.type and params.type:lower()
	local limit = tonumber(params.limit) or 50
	local found = { }
	for _, name in ipairs(sortedKeys(main.uniqueDB.list)) do
		local item = main.uniqueDB.list[name]
		local match = true
		if typeFilter and not ((item.type and item.type:lower() == typeFilter) or (item.base and item.base.subType and item.base.subType:lower() == typeFilter)) then
			match = false
		end
		if match and params.slot and not build.itemsTab:IsItemValidForSlot(item, params.slot) then
			match = false
		end
		-- max_level: only items the character can equip at that level (true = the build's level)
		local maxLevel = params.max_level == true and build.characterLevel or tonumber(params.max_level)
		if match and maxLevel and item.requirements and (item.requirements.level or 0) > maxLevel then
			match = false
		end
		if match and query then
			local hay = { item.name:lower(), (item.baseName or ""):lower() }
			for _, list in ipairs({ item.implicitModLines, item.explicitModLines }) do
				for _, ml in ipairs(list or { }) do
					hay[#hay + 1] = ml.line:lower()
				end
			end
			match = table.concat(hay, "\n"):find(query, 1, true) ~= nil
		end
		if match then
			found[#found + 1] = itemSummary(item, params.raw)
			if #found >= limit then break end
		end
	end
	return found
end

function methods.find_nodes(params)
	local query = params.query and params.query:lower()
	local limit = tonumber(params.limit) or 50
	local typeFilter = params.type
	local found = { }
	for _, id in ipairs(sortedKeys(build.spec.nodes)) do
		local node = build.spec.nodes[id]
		local match = node.dn ~= nil and (not typeFilter or node.type == typeFilter)
		if match and params.reachable and not (node.alloc or node.path) then
			match = false
		end
		if match and query then
			local hay = (node.dn or ""):lower() .. "\n" .. table.concat(node.sd or { }, "\n"):lower()
			match = hay:find(query, 1, true) ~= nil
		end
		if match and params.allocated ~= nil and (node.alloc or false) ~= params.allocated then
			match = false
		end
		if match then
			found[#found + 1] = nodeSummary(node)
		end
	end
	table.sort(found, function(a, b)
		local pa, pb = a.pathLength or math.huge, b.pathLength or math.huge
		if pa ~= pb then return pa < pb end
		return a.id < b.id
	end)
	local limited = { }
	for i = 1, math.min(limit, #found) do limited[i] = found[i] end
	return limited
end

function methods.shutdown()
	return { bye = true }
end

-- Config tab inputs (enemy level, resistance penalty, conditions...). params.vars: optional list of names.
-- Unset inputs fall back to PoB defaults, reported in `defaults` for the requested or known vars.
function methods.get_config(params)
	local input = build.configTab.input
	local values, defaults = object(), object()
	local wanted
	if type(params.vars) == "table" then
		wanted = { }
		for _, var in ipairs(params.vars) do wanted[var] = true end
	end
	for var, value in pairs(input) do
		if (not wanted or wanted[var]) and (type(value) ~= "table") then
			values[var] = num(value)
		end
	end
	for _, varData in ipairs(require("Modules.ConfigOptions")) do
		local var = varData.var
		if var and (not wanted or wanted[var]) and values[var] == nil then
			if varData.defaultIndex and varData.list then
				defaults[var] = varData.list[varData.defaultIndex].val
			elseif varData.defaultState ~= nil then
				defaults[var] = varData.defaultState
			end
		end
	end
	return { values = values, defaults = defaults }
end

-- Set config inputs, e.g. { values = { resistancePenalty = -20, enemyLevel = 30 } }; nil/false resets a value
function methods.set_config(params)
	if type(params.values) ~= "table" then
		error("params.values is required")
	end
	local input = build.configTab.configSets[build.configTab.activeConfigSetId].input
	for var, value in pairs(params.values) do
		if value == false and type(input[var]) ~= "boolean" then
			value = nil
		end
		input[var] = value
	end
	build.configTab:UpdateControls()
	build.configTab:AddUndoState()
	build.configTab:BuildModList()
	recalc()
	return methods.get_config({ vars = (function()
		local vars = { }
		for var in pairs(params.values) do vars[#vars + 1] = var end
		return vars
	end)() })
end

-- Mod support report (mod_support.lua): which mod lines PoB parses, per data category. Headless only:
-- it walks all item, unique and tree data (seconds; with fresh = true it re-parses everything)
local modSupport
function methods.mod_support(params)
	modSupport = modSupport or dofile(here .. "mod_support.lua")
	local report = modSupport(params)
	report.categories = object(report.categories)
	return report
end

-- ---------------------------------------------------------------------------
-- Compare tab: how agents show suggestions in the GUI
-- ---------------------------------------------------------------------------

-- Every comparison build added by an agent carries this label prefix; agents may only remove those
local AI_PREFIX = "AI: "

local function getCompareTab()
	if not build.compareTab then
		error("this build has no Compare tab")
	end
	return build.compareTab
end

local function isAiLabel(label)
	return type(label) == "string" and label:sub(1, #AI_PREFIX) == AI_PREFIX
end

function methods.compare_list()
	local tab = getCompareTab()
	local list = { }
	for i, entry in ipairs(tab.compareEntries) do
		list[#list + 1] = {
			index = i,
			label = entry.label,
			active = i == tab.activeCompareIndex,
			ai = isAiLabel(entry.label),
		}
	end
	return list
end

-- Add a build as a comparison entry. params: xml, label, show (switch the GUI to the Compare view), fields
function methods.compare_add(params)
	if type(params.xml) ~= "string" then
		error("params.xml is required")
	end
	local label = tostring(params.label or "suggestion")
	if not isAiLabel(label) then
		label = AI_PREFIX .. label
	end
	local tab = getCompareTab()
	if not tab:ImportBuild(params.xml, label) then
		error("Path of Building could not load the comparison build")
	end
	local index = #tab.compareEntries
	local entry = tab.compareEntries[index]
	if params.show then
		tab.activeCompareIndex = index
		tab:UpdateBuildSelector()
		build.viewMode = "COMPARE"
	end
	local base = pickStats(build.calcsTab.mainOutput, params.fields)
	local stats = pickStats(entry.calcsTab.mainOutput, params.fields)
	return { index = index, label = label, base = base, stats = stats, delta = diffStats(base, stats) }
end

-- Remove one agent comparison entry by index or exact label
function methods.compare_remove(params)
	local tab = getCompareTab()
	local index = tonumber(params.index)
	if not index and params.label then
		for i, entry in ipairs(tab.compareEntries) do
			if entry.label == params.label then
				index = i
			end
		end
	end
	local entry = index and tab.compareEntries[index]
	if not entry then
		error("no comparison entry " .. tostring(params.index or params.label))
	end
	if not isAiLabel(entry.label) then
		error("comparison entry '" .. tostring(entry.label) .. "' was not added by an agent")
	end
	tab:RemoveBuild(index)
	return methods.compare_list()
end

-- Remove all agent comparison entries (user entries stay)
function methods.compare_clear()
	local tab = getCompareTab()
	for i = #tab.compareEntries, 1, -1 do
		if isAiLabel(tab.compareEntries[i].label) then
			tab:RemoveBuild(i)
		end
	end
	return methods.compare_list()
end

-- ---------------------------------------------------------------------------
-- Dispatch
-- ---------------------------------------------------------------------------

-- Methods that may run in the GUI. The open build belongs to the user: in the GUI agents only read it,
-- evaluate hypotheticals and add comparison builds; all edits happen in headless engines.
-- open_build is the one exception: agents may open a build in the window when a task needs it.
local guiAllowed = {
	info = true, summary = true, stats = true, export_build = true, what_if = true,
	search_uniques = true, find_nodes = true, get_config = true,
	compare_add = true, compare_list = true, compare_remove = true, compare_clear = true,
	open_build = true,
}
local noBuildNeeded = { info = true, shutdown = true, open_build = true, mod_support = true }

local function dispatch(req)
	if type(req) ~= "table" then
		return { error = { message = "invalid request" } }
	end
	local handler = methods[req.method]
	if not handler then
		return { id = req.id, error = { message = "unknown method: " .. tostring(req.method) } }
	end
	if ctx.mode == "gui" and not guiAllowed[req.method] then
		return { id = req.id, error = { message = "method '" .. req.method .. "' is not allowed in the GUI; use a headless engine and propose the result via compare_add" } }
	end
	build = ctx.getBuild()
	if not build and not noBuildNeeded[req.method] then
		return { id = req.id, error = { message = "no build is open in Path of Building" } }
	end
	local ok, res = xpcall(handler, debug.traceback, req.params or { })
	if ok then
		return { id = req.id, result = res }
	end
	local msg = stripColors(tostring(res))
	return { id = req.id, error = { message = msg:match("^[^\n]*"), traceback = msg } }
end

return {
	methods = methods,
	dispatch = dispatch,
	encode = dkjson.encode,
	decode = dkjson.decode,
}

end

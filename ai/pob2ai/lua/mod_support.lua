-- PoB2AI mod support report: which mod lines Path of Building can parse.
--
-- Walks the mod data PoB ships (item affixes, runes, uniques, passive tree) and classifies every
-- line the same way the UI does:
--   ok          parsed into modifiers
--   ignored     parsed, but on purpose into no modifiers (the parser knows the line and drops it)
--   partial     parsed, but part of the line was not understood (UI: "(Not supported in PoB yet)")
--   unsupported not understood at all (UI: "(Not supported in PoB yet)")
-- Lines that only parse together with the next line (multi-line mods) are combined the way
-- Item.lua / PassiveTree.lua do it. Data is walked in key order, so the output is stable between runs.
--
-- Usage (inside a running PoB, after HeadlessWrapper): dofile(".../mod_support.lua")(params)
--   params.fresh       true: clear modLib.parseModCache first, so the report reflects the current
--                      ModParser.lua instead of Data/ModCache.lua (slower; use while editing the parser)
--   params.categories  list of categories ("affix:Item", "unique", "tree:Notable", ...) or prefixes ("affix",
--                      "tree") to include (default: all)
--   params.maxOwners   owners kept per line group (default 8)
-- Returns { source, categories = { [name] = counts }, uniques = { total, withIssues }, lines = { ... } }
-- where lines are groups of not-ok lines that share a template (numbers replaced by #).

local t_insert = table.insert

local CATEGORIES = {
	"affix:Item", "affix:ItemNoWeight", "affix:Corruption", "affix:Desecrated", "affix:Jewel",
	"affix:Flask", "affix:Charm", "affix:Runes", "unique",
	"tree:Normal", "tree:Notable", "tree:Keystone", "tree:ascendancy",
}

local function template(line)
	return (line:gsub("%(%-?[%d%.]+%-%-?[%d%.]+%)", "#"):gsub("%d+%.?%d*", "#"))
end

local function classify(modList, extra)
	if not modList or (extra and #modList == 0) then
		return "unsupported"
	elseif extra then
		return "partial"
	elseif #modList == 0 then
		return "ignored"
	end
	return "ok"
end

local function hasWeight(mod)
	for _, w in ipairs(mod.weightVal or { }) do
		if w > 0 then
			return true
		end
	end
	return false
end

return function(params)
	params = params or { }
	local maxOwners = tonumber(params.maxOwners) or 8
	local wanted
	if params.categories and #params.categories > 0 then
		wanted = { }
		for _, cat in ipairs(params.categories) do
			wanted[cat] = true
		end
	end
	-- A wanted entry is a category ("affix:Item") or its prefix ("affix", "tree")
	local function include(cat)
		return not wanted or wanted[cat] or wanted[cat:match("^[^:]+")] or false
	end

	if params.fresh then
		for k in pairs(modLib.parseModCache) do
			modLib.parseModCache[k] = nil
		end
	end

	local counts = { }
	local groups = { }
	local groupList = { }
	for _, cat in ipairs(CATEGORIES) do
		if include(cat) then
			counts[cat] = { lines = 0, ok = 0, ignored = 0, partial = 0, unsupported = 0 }
		end
	end

	local function record(cat, line, status, extra, owner)
		local c = counts[cat]
		c.lines = c.lines + 1
		c[status] = c[status] + 1
		if status == "ok" or status == "ignored" then
			return
		end
		local tmpl = template(line)
		local key = cat .. "\0" .. status .. "\0" .. tmpl
		local g = groups[key]
		if not g then
			g = { category = cat, status = status, template = tmpl, example = line, unparsed = extra, count = 0, owners = { }, ownerSeen = { } }
			groups[key] = g
			t_insert(groupList, g)
		end
		g.count = g.count + 1
		if owner and not g.ownerSeen[owner] then
			g.ownerSeen[owner] = true
			if #g.owners < maxOwners then
				t_insert(g.owners, owner)
			end
		end
	end

	-- Affix definitions: array part holds the lines (with roll ranges); parse at the middle of the range
	-- like the ModCache generator does, combining a line with the next one if only the pair parses
	local function recordAffix(cat, mod, owner)
		local n = #mod
		local i = 1
		while i <= n do
			local text = mod[i]
			local ranged = itemLib.applyRange(text, 0.5)
			local modList, extra = modLib.parseMod(ranged)
			if (not modList or extra) and mod[i + 1] then
				local combList, combExtra = modLib.parseMod(ranged .. " " .. itemLib.applyRange(mod[i + 1], 0.5), true)
				if combList and not combExtra then
					modList, extra = combList, combExtra
					text = text .. " / " .. mod[i + 1]
					i = i + 1
				end
			end
			record(cat, text, classify(modList, extra), extra, owner)
			i = i + 1
		end
	end

	for _, setName in ipairs({ "Item", "Corruption", "Desecrated", "Jewel", "Flask", "Charm" }) do
		for modId, mod in pairsSortByKey(data.itemMods[setName]) do
			local cat = "affix:" .. setName
			if setName == "Item" and not hasWeight(mod) then
				cat = "affix:ItemNoWeight"
			end
			if include(cat) then
				recordAffix(cat, mod, modId)
			end
		end
	end
	if include("affix:Runes") then
		for runeName, slots in pairsSortByKey(data.itemMods.Runes) do
			for slot, mod in pairsSortByKey(slots) do
				recordAffix("affix:Runes", mod, runeName .. " (" .. slot .. ")")
			end
		end
	end

	-- Uniques: parsed by Item.lua exactly as the UI shows them (all variants)
	local uniques
	if include("unique") then
		uniques = { total = 0, withIssues = 0 }
		local seen = { }
		for _, typeList in pairsSortByKey(data.uniques) do
			for _, raw in pairs(typeList) do
				local item = new("Item"):Item(raw, "UNIQUE", true)
				if item.base and not seen[item.name] then
					seen[item.name] = true
					uniques.total = uniques.total + 1
					local bad = false
					for _, listName in ipairs({ "implicitModLines", "explicitModLines", "enchantModLines", "runeModLines", "buffModLines" }) do
						for _, modLine in ipairs(item[listName] or { }) do
							local status = classify(modLine.modList, modLine.extra)
							if status == "partial" or status == "unsupported" then
								bad = true
							end
							record("unique", modLine.line, status, modLine.extra, item.name)
						end
					end
					if bad then
						uniques.withIssues = uniques.withIssues + 1
					end
				end
			end
		end
	end

	-- Passive tree (latest version): re-run PassiveTree:ProcessStats on a copy so a fresh report sees
	-- the current parser while the loaded tree stays untouched
	local tree = main.tree[latestTreeVersion]
	for _, node in pairsSortByKey(tree.nodes) do
		if node.sd and #node.sd > 0 then
			local cat = node.ascendancyName and "tree:ascendancy" or ("tree:" .. (node.type or "Normal"))
			if include(cat) then
				counts[cat] = counts[cat] or { lines = 0, ok = 0, ignored = 0, partial = 0, unsupported = 0 }
				local copy = { id = node.id, dn = node.dn, type = node.type, sd = copyTable(node.sd) }
				if params.fresh then
					tree:ProcessStats(copy)
				else
					copy.sd, copy.mods = node.sd, node.mods
				end
				local owner = node.dn .. (node.ascendancyName and (" (" .. node.ascendancyName .. ")") or "") .. " #" .. node.id
				for i, line in ipairs(copy.sd) do
					local m = copy.mods and copy.mods[i]
					if m and not m.combined then
						local list, extra = m.list, m.extra
						if extra or not list then
							-- After a failed combination PoB keeps the result of the last (longest) attempt;
							-- report the line on its own instead
							list, extra = modLib.parseMod(line)
						end
						record(cat, line, classify(list, extra), extra, owner)
					end
				end
			end
		end
	end

	for _, g in ipairs(groupList) do
		g.ownerSeen = nil
	end
	table.sort(groupList, function(a, b)
		if a.category ~= b.category then
			return a.category < b.category
		elseif a.count ~= b.count then
			return a.count > b.count
		end
		return a.template < b.template
	end)

	return {
		source = params.fresh and "parser" or "cache",
		categories = counts,
		uniques = uniques,
		lines = groupList,
	}
end

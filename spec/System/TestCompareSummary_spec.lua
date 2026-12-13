describe("CompareTab summary", function()
	before_each(function()
		newBuild()
	end)

	local function summaryRows(compareTab, onlyDifferences)
		local compareEntry = compareTab:GetActiveCompare()
		local env = build.calcsTab.mainEnv
		local compareEnv = compareEntry.calcsTab.mainEnv
		return compareTab:GetStatRows(build.displayStats, build.calcsTab.mainOutput, compareEntry:GetOutput(),
			env.player, compareEnv.player, onlyDifferences)
	end

	local function findRow(rows, label)
		for _, row in ipairs(rows) do
			if row.label == label then
				return row
			end
		end
	end

	it("lists only the stats that differ when asked to", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local compareTab = build.compareTab
		local xml = build:SaveDB("test")
		build.itemsTab:CreateDisplayItemFromRaw([[
Body Armour
Garment
+50 to maximum Life
]])
		build.itemsTab:AddDisplayItem()
		runCallback("OnFrame")
		assert.is_true(compareTab:ImportBuild(xml, "Without the armour"))
		runCallback("OnFrame")

		local allRows = summaryRows(compareTab, false)
		local changedRows = summaryRows(compareTab, true)
		assert.is_true(#changedRows > 0)
		assert.is_true(#changedRows < #allRows)

		local life = findRow(changedRows, "Total Life")
		assert.is_not_nil(life)
		assert.are.equal("-", life.diffStr:sub(1, 1)) -- the compared build has no armour, so less life
		for _, row in ipairs(changedRows) do
			assert.is_true(row.spacer or row.diffStr ~= "" or row.primaryStr ~= row.compareStr)
		end
		-- No leading, trailing or doubled section spacers after filtering
		assert.is_nil(changedRows[1].spacer)
		assert.is_nil(changedRows[#changedRows].spacer)
		for i = 2, #changedRows do
			assert.is_false(changedRows[i].spacer and changedRows[i - 1].spacer or false)
		end
	end)

	it("hides equal item slots and skill groups when showing only differences", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local compareTab = build.compareTab
		local xml = build:SaveDB("test")
		build.itemsTab:CreateDisplayItemFromRaw([[
Body Armour
Garment
+50 to maximum Life
]])
		build.itemsTab:AddDisplayItem()
		build.skillsTab:PasteSocketGroup("Frostbolt 20/0  1")
		runCallback("OnFrame")
		assert.is_true(compareTab:ImportBuild(xml, "Without the armour"))
		runCallback("OnFrame")

		local drawString = _G.DrawString
		local function drawnText(view, onlyDifferences)
			compareTab.compareViewMode = view
			compareTab.itemsShowOnlyDifferences = onlyDifferences
			compareTab.skillsShowOnlyDifferences = onlyDifferences
			local lines = { }
			_G.DrawString = function(x, y, align, height, font, text)
				table.insert(lines, text)
			end
			compareTab:Draw({ x = 0, y = 0, width = 1600, height = 2000 }, { })
			_G.DrawString = drawString
			return table.concat(lines, "\n")
		end

		local items = drawnText("ITEMS", true)
		assert.truthy(items:find("Body Armour:", 1, true))
		assert.is_nil(items:find("Helmet:", 1, true))
		assert.truthy(drawnText("ITEMS", false):find("Helmet:", 1, true))

		local skills = drawnText("SKILLS", true)
		-- Gem lines read "<name>^7 <level>" (the main skill dropdown draws the bare name)
		assert.truthy(skills:find("Frostbolt^7", 1, true))
		assert.is_nil(skills:find("Fireball^7", 1, true))
		assert.truthy(drawnText("SKILLS", false):find("Fireball^7", 1, true))
	end)

	it("draws every view with and without showing only differences", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local compareTab = build.compareTab
		assert.is_true(compareTab:ImportBuild(build:SaveDB("test"), "Copy"))
		runCallback("OnFrame")
		for _, view in ipairs({ { "SUMMARY", "summary" }, { "ITEMS", "items" }, { "SKILLS", "skills" }, { "CONFIG", "config" }, { "CALCS", "calcs" } }) do
			compareTab.compareViewMode = view[1]
			for _, only in ipairs({ true, false }) do
				compareTab[view[2] .. "ShowOnlyDifferences"] = only
				compareTab:Draw({ x = 0, y = 0, width = 1600, height = 1000 }, { })
			end
			assert.is_true(compareTab.controls[view[2] .. "ShowOnlyDifferencesCheck"]:IsShown())
		end
		-- "Show All Configurations" does nothing while only differences are shown
		compareTab.configShowOnlyDifferences = true
		assert.is_false(compareTab.controls.configToggleBtn:IsEnabled())
	end)

	it("draws the summary with the difference column next to the stat name", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local compareTab = build.compareTab
		assert.is_true(compareTab:ImportBuild(build:SaveDB("test"), "Copy"))
		compareTab.compareViewMode = "SUMMARY"
		compareTab.summaryShowOnlyDifferences = false
		compareTab:Draw({ x = 0, y = 0, width = 1600, height = 1000 }, { })
		local check = compareTab.controls.summaryShowOnlyDifferencesCheck
		assert.is_true(check:IsShown())
	end)
end)

describe("TestModParserCoverage", function()
	before_each(function()
		newBuild()
	end)

	teardown(function()
		-- newBuild() takes care of resetting everything in setup()
	end)

	local function parse(line)
		local modList, extra = modLib.parseMod(line)
		assert.is_nil(extra)
		assert.is_true(modList ~= nil and #modList > 0)
		return modList
	end

	local function findTag(mod, tagType)
		for _, tag in ipairs(mod) do
			if tag.type == tagType then
				return tag
			end
		end
	end

	-- { line, expected fields of the first mod, optional { tag type, tag field, value } }
	local cases = {
		{ "17% increased Mana Cost Efficiency of Spells", { name = "ManaCostEfficiency", type = "INC", value = 17 }, { "SkillType", "skillType", SkillType.Spell } },
		{ "11% increased Mana Cost Efficiency of Channelling Skills", { name = "ManaCostEfficiency", type = "INC", value = 11 }, { "SkillType", "skillType", SkillType.Channel } },
		{ "12% increased Mana Cost Efficiency of Skills used by Totems", { name = "ManaCostEfficiency", keywordFlags = KeywordFlag.Totem } },
		{ "50% increased Cost Efficiency of Skills used by Totems", { name = "CostEfficiency", keywordFlags = KeywordFlag.Totem } },
		{ "+75% Surpassing chance to Pierce a target", { name = "PierceChance", type = "BASE", value = 75 } },
		{ "15% increased chance to Poison", { name = "PoisonChance", type = "INC", value = 15 } },
		{ "15% increased chance to inflict Bleeding", { name = "BleedChance", type = "INC", value = 15 } },
		{ "+1% to Maximum Elemental Resistances while you have a Totem", { name = "ElementalResistMax", type = "BASE", value = 1 }, { "Condition", "var", "HaveTotem" } },
		{ "50% increased Damage with Shield Skills", { name = "Damage", type = "INC", value = 50 }, { "SkillType", "skillType", SkillType.ShieldSkill } },
		{ "Lightning Skills Chain +1 times", { name = "ChainCountMax", type = "BASE", value = 1 }, { "SkillType", "skillType", SkillType.Lightning } },
		{ "Projectiles have 50% additional chance to Chain", { name = "ChainChance", type = "BASE", value = 50, flags = ModFlag.Projectile } },
		{ "Projectile Attacks have 30% chance to Chain", { name = "ChainChance", type = "BASE", value = 30, flags = bit.bor(ModFlag.Attack, ModFlag.Projectile) } },
		{ "Non-Channelling Skills deal 10% increased Spell Damage per 100 maximum Life", { name = "Damage", type = "INC", value = 10 }, { "PerStat", "stat", "Life" } },
		{ "Hits with this Weapon Penetrate 20% Cold Resistance", { name = "ColdPenetration", type = "BASE", value = 20 }, { "Condition", "var", "{Hand}Attack" } },
		{ "Critical Hits Impale", { name = "ImpaleChance", type = "BASE", value = 100 }, { "Condition", "var", "CriticalStrike" } },
		{ "12% increased Impale Magnitude", { name = "ImpaleEffect", type = "INC", value = 12 } },
		{ "You can apply +2 Maximum Impales on targets", { name = "ImpaleStacksMax", type = "BASE", value = 2 } },
		{ "+1 to Trap Limit", { name = "ActiveTrapLimit", type = "BASE", value = 1 } },
		{ "1% increased Chaos Damage over Time per 1% Capped Chaos Resistance", { name = "ChaosDamage", type = "INC", value = 1 }, { "PerStat", "stat", "ChaosResist" } },
		{ "Invocation Spells have 20% increased Critical Damage Bonus", { name = "CritMultiplier", type = "INC", value = 20 }, { "Condition", "var", "InvocationSkill" } },
	}
	for _, case in ipairs(cases) do
		it("parses '" .. case[1] .. "'", function()
			local mod = parse(case[1])[1]
			for field, value in pairs(case[2]) do
				assert.are.equals(value, mod[field])
			end
			if case[3] then
				local tag = findTag(mod, case[3][1])
				assert.is_not_nil(tag)
				assert.are.equals(case[3][3], tag[case[3][2]])
			end
		end)
	end

	it("adds both stun and ailment threshold", function()
		runCallback("OnFrame")
		local baseStun = build.calcsTab.mainOutput.StunThreshold
		local baseAilment = build.calcsTab.mainOutput.AilmentThreshold
		build.configTab.input.customMods = "+50 to Stun and Ailment Threshold"
		build.configTab:BuildModList()
		runCallback("OnFrame")
		assert.are.equals(baseStun + 50, build.calcsTab.mainOutput.StunThreshold)
		assert.are.equals(baseAilment + 50, build.calcsTab.mainOutput.AilmentThreshold)
	end)

	it("counts Surpassing chance to Pierce towards the pierce count", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local basePierce = build.calcsTab.mainOutput.PierceCount
		build.configTab.input.customMods = "+150% Surpassing chance to Pierce a target"
		build.configTab:BuildModList()
		runCallback("OnFrame")
		assert.are.near(basePierce + 1.5, build.calcsTab.mainOutput.PierceCount, 0.001)
	end)

	it("lowers spell mana cost with Mana Cost Efficiency of Spells", function()
		build.skillsTab:PasteSocketGroup("Fireball 20/0  1")
		runCallback("OnFrame")
		local baseCost = build.calcsTab.mainOutput.ManaCost
		build.configTab.input.customMods = "100% increased Mana Cost Efficiency of Spells"
		build.configTab:BuildModList()
		runCallback("OnFrame")
		assert.is_true(baseCost > 0)
		assert.is_true(build.calcsTab.mainOutput.ManaCost < baseCost)
	end)
end)

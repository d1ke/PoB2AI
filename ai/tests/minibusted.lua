-- Minimal busted-compatible runner for PoB's specs (spec/System/*_spec.lua), for machines without busted
-- (busted needs a C compiler on Windows). Pure Lua: describe/it/before_each/after_each/setup/teardown/
-- pending/finally and the common luassert forms (assert.are.equals, is_true, is_nil, same, near, matches,
-- has_error, negations). Tags: names containing #builds are skipped, as in .busted. spy/stub/mock are not
-- supported (those tests fail). CI uses real busted; treat this as a local smoke test and compare its
-- results with a run on the base commit, not with zero failures.
--
-- Usage (cwd = src, env as for headless PoB):
--   ../luajit/luajit.exe ../ai/tests/minibusted.lua ../spec/System/TestItemMods_spec.lua result.txt
-- The result file has "<spec> pass N fail N skip N" and one "FAIL ..." line per failed test.
local specPath, resultPath = arg[1], arg[2]
dofile("HeadlessWrapper.lua")

local realAssert = assert
local function deepEq(a, b, seen)
	if a == b then return true end
	if type(a) ~= "table" or type(b) ~= "table" then return false end
	seen = seen or { }
	if seen[a] == b then return true end -- cycle: assume equal, like luassert
	seen[a] = b
	for k, v in pairs(a) do if not deepEq(v, b[k], seen) then return false end end
	for k in pairs(b) do if a[k] == nil then return false end end
	return true
end
local function show(v)
	if type(v) == "string" then return string.format("%q", v) end
	if type(v) == "table" then
		local ok, s = pcall(function() local d = require("dkjson"); return d.encode(v) end)
		return ok and s or tostring(v)
	end
	return tostring(v)
end
local modifiers = { are = true, is = true, has = true, was = true, does = true, ["have"] = true, ["to"] = true, be = true }
local function evaluate(tokens, ...)
	local neg = false
	local name
	for _, t in ipairs(tokens) do
		if t == "not" or t == "no" then neg = not neg
		elseif not modifiers[t] then name = t end
	end
	local n = select("#", ...)
	local a1, a2, a3, a4 = ...
	if not name then
		if not a1 then error(a2 or "assertion failed!", 2) end
		return a1, select(2, ...)
	end
	local ok, msg
	if name == "equals" or name == "equal" then
		ok = a1 == a2; msg = "expected " .. show(a1) .. " got " .. show(a2)
	elseif name == "same" then
		ok = deepEq(a1, a2); msg = "expected same " .. show(a1) .. " got " .. show(a2)
	elseif name == "true" then ok = a1 == true; msg = "expected true got " .. show(a1)
	elseif name == "false" then ok = a1 == false; msg = "expected false got " .. show(a1)
	elseif name == "nil" then ok = a1 == nil; msg = "expected nil got " .. show(a1)
	elseif name == "truthy" then ok = (a1 ~= nil and a1 ~= false); msg = "expected truthy got " .. show(a1)
	elseif name == "falsy" then ok = not a1; msg = "expected falsy got " .. show(a1)
	elseif name == "near" then ok = type(a2) == "number" and math.abs(a1 - a2) <= a3; msg = "expected " .. show(a1) .. " +- " .. show(a3) .. " got " .. show(a2)
	elseif name == "matches" then ok = type(a2) == "string" and a2:find(a1, a3, a4) ~= nil; msg = "expected " .. show(a2) .. " to match " .. show(a1)
	elseif name == "error" or name == "errors" then
		local pok, err = pcall(a1)
		ok = not pok
		if ok and a2 ~= nil and type(err) == "string" then ok = err:find(a2, 1, true) ~= nil end
		msg = "expected error " .. show(a2) .. " got " .. show(err)
	elseif name == "table" or name == "function" or name == "string" or name == "number" or name == "boolean" then
		ok = type(a1) == name; msg = "expected " .. name .. " got " .. type(a1)
	elseif name == "fail" then ok = false; msg = tostring(a1)
	else
		error("minibusted: unsupported assertion " .. table.concat(tokens, "."), 2)
	end
	if neg then ok = not ok; msg = "(negated) " .. msg end
	if not ok then error(msg, 2) end
	return true
end
local function chain(tokens)
	return setmetatable({}, {
		__index = function(_, k)
			local t = { unpack(tokens) }
			for w in tostring(k):gmatch("[^_]+") do t[#t + 1] = w:lower() end
			return chain(t)
		end,
		__call = function(_, ...) return evaluate(tokens, ...) end,
	})
end
assert = chain({})

-- Spec tree
local root = { name = "", children = {}, before = {}, after = {}, setup = {}, teardown = {} }
local current = root
local function block(name, fn)
	local b = { name = name, children = {}, before = {}, after = {}, setup = {}, teardown = {}, parent = current }
	table.insert(current.children, b)
	local prev = current
	current = b
	fn()
	current = prev
end
describe = block
context = block
insulate = function(name, fn) if type(name) == "function" then fn = name; name = "insulate" end block(name, fn) end
expose = insulate
it = function(name, fn) table.insert(current.children, { name = name, test = fn, parent = current }) end
pending = function(name) table.insert(current.children, { name = name, pending = true, parent = current }) end
before_each = function(fn) table.insert(current.before, fn) end
after_each = function(fn) table.insert(current.after, fn) end
setup = function(fn) table.insert(current.setup, fn) end
lazy_setup = setup
strict_setup = setup
teardown = function(fn) table.insert(current.teardown, fn) end
lazy_teardown = teardown
strict_teardown = teardown
local finallies
finally = function(fn) table.insert(finallies, fn) end
spy = setmetatable({}, { __index = function() error("minibusted: spy unsupported") end })
stub = function() error("minibusted: stub unsupported") end
mock = function() error("minibusted: mock unsupported") end

local okLoad, loadErr = pcall(dofile, specPath)
local results = { pass = 0, fail = 0, skip = 0, failures = {} }
if not okLoad then
	results.fail = results.fail + 1
	table.insert(results.failures, "LOAD: " .. tostring(loadErr))
end

local function fullName(node)
	local parts = {}
	while node and node.name ~= "" do table.insert(parts, 1, node.name); node = node.parent end
	return table.concat(parts, " / ")
end
local function chainOf(node)
	local list = {}
	while node do table.insert(list, 1, node); node = node.parent end
	return list
end
local function run(b)
	if b.name:find("#builds") then return end
	for _, fn in ipairs(b.setup) do local ok, e = pcall(fn); if not ok then table.insert(results.failures, "SETUP " .. fullName(b) .. ": " .. tostring(e)) end end
	for _, c in ipairs(b.children) do
		if c.test then
			if c.name:find("#builds") then
				results.skip = results.skip + 1
			else
				finallies = {}
				local ok, err = true, nil
				for _, anc in ipairs(chainOf(b)) do
					for _, fn in ipairs(anc.before) do
						if ok then ok, err = xpcall(fn, debug.traceback) end
					end
				end
				if ok then ok, err = xpcall(c.test, debug.traceback) end
				local anc = chainOf(b)
				for i = #anc, 1, -1 do
					for _, fn in ipairs(anc[i].after) do pcall(fn) end
				end
				for _, fn in ipairs(finallies) do pcall(fn) end
				if ok then
					results.pass = results.pass + 1
				else
					results.fail = results.fail + 1
					table.insert(results.failures, fullName(c) .. ": " .. tostring(err):match("^[^\n]*"))
				end
			end
		elseif c.pending then
			results.skip = results.skip + 1
		else
			run(c)
		end
	end
	for _, fn in ipairs(b.teardown) do pcall(fn) end
end
run(root)

local f = realAssert(io.open(resultPath, "w"))
f:write(string.format("%s\tpass %d\tfail %d\tskip %d\n", specPath, results.pass, results.fail, results.skip))
for _, l in ipairs(results.failures) do f:write("  FAIL ", l, "\n") end
f:close()
os.exit(0)

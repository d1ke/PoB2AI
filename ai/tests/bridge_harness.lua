-- Test stand for the GUI bridge: runs gui_bridge.lua inside a headless PoB, as if it were the window.
-- Usage (cwd = src): luajit bridge_harness.lua <bridge lua dir> <info file> <build xml file>
-- Prints READY on stdout once the bridge listens; serves until killed (or 10 minutes pass).

local bridgeDir, infoFile, buildFile = arg[1], arg[2], arg[3]

local stderr = io.stderr
print = function(...)
	local parts = { }
	for i = 1, select("#", ...) do
		parts[i] = tostring(select(i, ...))
	end
	stderr:write(table.concat(parts, "\t"), "\n")
end
local realRead = io.read
io.read = function() return nil end
dofile("HeadlessWrapper.lua")
io.read = realRead

local f = assert(io.open(buildFile, "r"))
local xml = f:read("*a")
f:close()
loadBuildFromXML(xml, "harness")
-- A comparison the "user" added; agents must not be able to remove it
assert(build.compareTab:ImportBuild(xml, "My own comparison"))

local bridge = assert(assert(loadfile(bridgeDir .. "gui_bridge.lua"))({
	force = true,
	infoFile = infoFile,
	logFile = infoFile .. ".log",
	ports = { 49150, 49159 },
}), "bridge did not start")

io.stdout:write("READY ", bridge.port, "\n")
io.stdout:flush()

local socket = require("socket")
local stopAt = os.time() + 600
local nextMainFrame = 0
while os.time() < stopAt do
	-- Like the window: PoB's own frame (mode switches, recalculation), then the bridge
	if socket.gettime() >= nextMainFrame then
		runCallback("OnFrame")
		nextMainFrame = socket.gettime() + 0.05
	end
	bridge:OnFrame()
	socket.sleep(0.002)
end
bridge:Close()

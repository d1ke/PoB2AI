-- PoB2AI headless engine server.
--
-- Runs Path of Building headless and answers JSON requests, one per line:
--   stdin : {"id": 1, "method": "stats", "params": {...}}
--   stdout: {"id": 1, "result": ...} | {"id": 1, "error": {"message": "...", "traceback": "..."}}
-- Everything PoB itself prints goes to stderr, so stdout carries protocol lines only.
-- Must be started with the current directory set to PoB's src/ folder.
-- The methods live in methods.lua (shared with the in-GUI bridge).

local realStdout = io.stdout
local stderr = io.stderr
local here = (arg and arg[0] or ""):match("^(.*[/\\])") or "./"

-- Route all PoB console output to stderr
print = function(...)
	local parts = { }
	for i = 1, select("#", ...) do
		parts[i] = tostring(select(i, ...))
	end
	stderr:write(table.concat(parts, "\t"), "\n")
	stderr:flush()
end

-- HeadlessWrapper waits for a key press on startup errors; never block on stdin while loading
local realRead = io.read
io.read = function() return nil end
dofile("HeadlessWrapper.lua")
io.read = realRead

local engine = dofile(here .. "methods.lua")({
	mode = "headless",
	getBuild = function() return launch.main.modes["BUILD"] end,
	recalc = function(b)
		b.buildFlag = true
		runCallback("OnFrame")
	end,
})

local function send(msg)
	realStdout:write(engine.encode(msg), "\n")
	realStdout:flush()
end

if launch.promptMsg or not build then
	send({ id = 0, error = { message = "PoB failed to start: " .. tostring(launch.promptMsg) } })
	os.exit(1)
end

send({ id = 0, result = { ready = true, info = engine.dispatch({ id = 0, method = "info" }).result } })

while true do
	local line = realRead("*l")
	if not line then break end
	if line:match("%S") then
		local req, _, decodeErr = engine.decode(line)
		if type(req) ~= "table" then
			send({ id = nil, error = { message = "invalid JSON request: " .. tostring(decodeErr) } })
		else
			send(engine.dispatch(req))
			if req.method == "shutdown" then break end
		end
	end
end

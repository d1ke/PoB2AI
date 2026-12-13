-- PoB2AI GUI bridge: lets AI agents talk to a running Path of Building window.
--
-- Loaded by the PoB2AI hook in src/Launch.lua. Returns a bridge object whose :OnFrame() is called
-- every frame, or nil when the bridge stays off (headless runs, POB2AI_BRIDGE=0, no luasocket).
--
-- Transport: TCP on 127.0.0.1 (first free port of 49100-49109), JSON lines, same requests and
-- responses as the headless server (methods.lua, mode "gui"). The first request on a connection must be
--   {"id": 1, "method": "hello", "params": {"token": "<token>"}}
-- The port and token are written to ai/.gui_bridge.json for local clients (pob2ai.PobEngine.connect_gui).
-- All requests run on PoB's main thread between frames, so they never race with the UI.
--
-- Optional argument (used by tests to run the bridge inside a headless PoB):
--   { force = true, infoFile = "<path>", ports = { first, last } }

local opts = ... or { }

local here = debug.getinfo(1, "S").source:match("^@(.*[/\\])") or "../ai/pob2ai/lua/"

if os.getenv("POB2AI_BRIDGE") == "0" then
	return nil
end
-- SimpleGraphic API functions are C functions in the GUI and Lua stubs in headless runs
if not opts.force and debug.getinfo(GetScreenSize, "S").what ~= "C" then
	return nil
end

local okSocket, socket = pcall(require, "socket")
if not okSocket then
	ConPrintf("PoB2AI bridge: luasocket unavailable (%s)", tostring(socket))
	return nil
end

local engine = dofile(here .. "methods.lua")({
	mode = "gui",
	getBuild = function()
		local main = launch.main
		if main and main.mode == "BUILD" then
			return main.modes["BUILD"]
		end
	end,
	recalc = function(b)
		-- The GUI recalculates on its next frame
		b.buildFlag = true
	end,
})

local function makeToken()
	math.randomseed(os.time() + math.floor((os.clock() * 1e6) % 1e6))
	local seed = tostring({ }) .. tostring(os.clock())
	local parts = { }
	for i = 1, 4 do
		parts[i] = string.format("%08x", (math.random(0, 0x7fffffff) + #seed * i) % 0x100000000)
	end
	return table.concat(parts)
end

local server = socket.tcp()
server:setoption("reuseaddr", false)
local firstPort, lastPort = 49100, 49109
if opts.ports then
	firstPort, lastPort = opts.ports[1], opts.ports[2]
end
local port
for p = firstPort, lastPort do
	if server:bind("127.0.0.1", p) then
		port = p
		break
	end
end
if not port or not server:listen(4) then
	server:close()
	ConPrintf("PoB2AI bridge: no free port in %d-%d", firstPort, lastPort)
	return nil
end
server:settimeout(0)

local token = makeToken()
local infoFile = opts.infoFile or (here .. "../../.gui_bridge.json")
do
	local f = io.open(infoFile, "w")
	if f then
		f:write(engine.encode({ host = "127.0.0.1", port = port, token = token, pobVersion = launch.versionNumber }))
		f:close()
	else
		ConPrintf("PoB2AI bridge: cannot write %s", infoFile)
	end
end
ConPrintf("PoB2AI bridge listening on 127.0.0.1:%d", port)

local logFile = opts.logFile or (here .. "../../.gui_bridge.log")
local function log(fmt, ...)
	local f = io.open(logFile, "a")
	if f then
		f:write(os.date("%H:%M:%S "), string.format(fmt, ...), "\n")
		f:close()
	end
end
do
	local f = io.open(logFile, "w")
	if f then f:close() end
end
log("listening on 127.0.0.1:%d (PoB %s)", port, tostring(launch.versionNumber))

-- Wall clock in ms (GetTime is 0 in headless runs)
local function now()
	local t = GetTime()
	if t and t > 0 then return t end
	return os.clock() * 1000
end

local bridge = {
	port = port,
	infoFile = infoFile,
	logFile = logFile,
	clients = { },
	-- Time budget per frame (ms) so long request queues don't freeze the window
	frameBudget = 50,
	-- Longest wait for agent traffic per frame while the window is inactive (s); caps background FPS
	idleWait = 0.1,
	frames = 0,
	lastHeartbeat = now(),
}

-- SimpleGraphic runs OnFrame for an inactive window only while the cursor is over it or a sub-script
-- is running (ui_main.cpp, ui_main_c::Frame). Without frames the bridge cannot answer, so keep a
-- sleeping sub-script alive. It stops within 0.25 s when PoB exits (the stop hook fires on the next line).
local keepAliveScript = [[
local socket = require("socket")
while true do
	socket.sleep(0.25)
end
]]

local function startKeepAlive()
	if opts.force or not LaunchSubScript then
		return nil
	end
	local id = LaunchSubScript(keepAliveScript, "", "")
	if id then
		launch:RegisterSubScript(id)
		log("keep-alive sub-script started")
	else
		log("keep-alive sub-script failed to start")
	end
	return id
end
bridge.keepAlive = startKeepAlive()

-- Is the PoB window the active one? (only checked on Windows; the Lua thread owns the window)
local isWindowActive
do
	local okFfi, ffi = pcall(require, "ffi")
	if okFfi and ffi.os == "Windows" then
		pcall(ffi.cdef, "void* GetActiveWindow(void);")
		isWindowActive = function()
			local ok, hwnd = pcall(ffi.C.GetActiveWindow)
			return not ok or hwnd ~= nil
		end
	else
		isWindowActive = function() return true end
	end
end

local function sendAll(client, data)
	-- Responses can be large (exported builds, raw item text): keep sending until done
	client.sock:settimeout(5)
	local pos = 1
	while pos <= #data do
		local last, err, partialLast = client.sock:send(data, pos)
		if last then
			pos = last + 1
		elseif err == "timeout" and partialLast and partialLast >= pos then
			pos = partialLast + 1
		else
			client.sock:settimeout(0)
			error("send failed: " .. tostring(err))
		end
	end
	client.sock:settimeout(0)
end

local function send(client, msg)
	sendAll(client, engine.encode(msg) .. "\n")
end

local function handle(client, line)
	local req, _, decodeErr = engine.decode(line)
	if type(req) ~= "table" then
		send(client, { error = { message = "invalid JSON request: " .. tostring(decodeErr) } })
		return
	end
	if not client.authed then
		if req.method == "hello" and type(req.params) == "table" and req.params.token == token then
			client.authed = true
			log("client %d authenticated", client.n)
			send(client, { id = req.id, result = { ok = true, info = engine.dispatch({ method = "info" }).result } })
		else
			log("client %d rejected (no valid hello)", client.n)
			send(client, { id = req.id, error = { message = "authentication required: send hello with the token from " .. infoFile } })
			client.closed = true
		end
		return
	end
	if req.method == "shutdown" then
		-- Disconnect the agent; never close the user's PoB window
		send(client, { id = req.id, result = { bye = true } })
		client.closed = true
		return
	end
	local started = now()
	local resp = engine.dispatch(req)
	local encoded = engine.encode(resp) .. "\n"
	log("client %d %s -> %s in %d ms, %d bytes", client.n, tostring(req.method), resp.error and ("error: " .. tostring(resp.error.message)) or "ok", now() - started, #encoded)
	sendAll(client, encoded)
end

local clientCounter = 0

function bridge:Serve()
	-- Accept new connections
	while true do
		local sock = server:accept()
		if not sock then break end
		sock:settimeout(0)
		clientCounter = clientCounter + 1
		self.clients[#self.clients + 1] = { sock = sock, buf = "", n = clientCounter }
		log("client %d connected", clientCounter)
	end
	-- Serve requests within the frame budget
	local deadline = now() + self.frameBudget
	for _, client in ipairs(self.clients) do
		while not client.closed and now() < deadline do
			local line, err, partial = client.sock:receive("*l", client.buf)
			if line then
				client.buf = ""
				if line:match("%S") then
					local ok, handleErr = pcall(handle, client, line)
					if not ok then
						log("client %d error: %s", client.n, tostring(handleErr))
						ConPrintf("PoB2AI bridge error: %s", tostring(handleErr))
						client.closed = true
					end
				end
			elseif err == "timeout" then
				client.buf = partial or ""
				break
			else
				client.closed = true
			end
		end
	end
	-- Drop closed connections
	for i = #self.clients, 1, -1 do
		local client = self.clients[i]
		if client.closed then
			client.sock:close()
			table.remove(self.clients, i)
			log("client %d disconnected", client.n)
		end
	end
end

-- Called every frame by the hook in src/Launch.lua; never throws
function bridge:OnFrame()
	self.frames = self.frames + 1
	local t = now()
	if t - self.lastHeartbeat >= 5000 then
		log("heartbeat: %d frames in %.1f s, %d clients", self.frames, (t - self.lastHeartbeat) / 1000, #self.clients)
		self.frames = 0
		self.lastHeartbeat = t
	end
	local ok, err = pcall(self.Serve, self)
	if not ok then
		log("serve error: %s", tostring(err))
		ConPrintf("PoB2AI bridge error: %s", tostring(err))
	end
	if self.keepAlive and not IsSubScriptRunning(self.keepAlive) then
		self.keepAlive = startKeepAlive()
	end
	-- In the background the keep-alive makes PoB render continuously; instead of spinning, wait for
	-- agent traffic (wakes immediately on a connection or request) up to idleWait per frame.
	if self.keepAlive and not isWindowActive() then
		local watch = { server }
		for _, client in ipairs(self.clients) do
			watch[#watch + 1] = client.sock
		end
		pcall(socket.select, watch, nil, self.idleWait)
	end
end

function bridge:Close()
	if self.keepAlive then
		AbortSubScript(self.keepAlive)
		self.keepAlive = nil
	end
	for _, client in ipairs(self.clients) do
		client.sock:close()
	end
	self.clients = { }
	server:close()
	os.remove(infoFile)
	log("closed")
end

return bridge

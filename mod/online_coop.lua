local started = false
local hooked = false
local seq = 0
local frame = 0
local openDialog = nil
local openCount = 0
local applying = false
local applied = ""
local shown = ""
local locked = false
local sceneName = ""
local sentScene = ""
local switchedTo = ""
local lastPose = ""

local function clean(value)
  local text = tostring(value)
  return string.gsub(text, "[\t\r\n]", " ")
end

local function bridgeDir()
  local base = ""
  if FileGetProjectDirectory then
    base = FileGetProjectDirectory() or ""
  end
  local slash = string.sub(base, -1)
  if base ~= "" and slash ~= "/" and slash ~= "\\" then
    base = base .. "/"
  end
  return base .. "OnlineCoop/"
end

local function readInbox()
  if not io or not io.open then
    return nil
  end
  local file = io.open(bridgeDir() .. "inbox.txt", "r")
  if not file then
    return nil
  end
  local text = file:read("*a")
  file:close()
  if not text then
    return nil
  end
  local state = {}
  for line in string.gmatch(text, "[^\n]+") do
    local key, value = string.match(line, "^([%w_]+)=(.*)$")
    if key then
      state[key] = value
    end
  end
  if not state.rev then
    return nil
  end
  return state
end

local function emit(kind, fields)
  if not io or not io.open then
    return
  end
  seq = seq + 1
  local parts = {tostring(seq), kind}
  for index = 1, #fields do
    parts[#parts + 1] = clean(fields[index])
  end
  local file = io.open(bridgeDir() .. "outbox.txt", "a")
  if not file then
    return
  end
  file:write(table.concat(parts, "\t") .. "\n")
  file:close()
end

local function choiceId(item, index)
  if type(item) == "table" and item["Choice ID"] ~= nil then
    return tostring(item["Choice ID"])
  end
  return tostring(index)
end

local function choiceList(dialog)
  local ids = {}
  if not DlgGetChoices then
    return ids
  end
  local choices = DlgGetChoices(dialog)
  if type(choices) ~= "table" or not table.getn then
    return ids
  end
  for index = 1, table.getn(choices) do
    ids[index] = choiceId(choices[index], index)
  end
  return ids
end

local function playerAgent()
  if not Character_GetMain then
    return nil
  end
  local character = Character_GetMain()
  if not character then
    return nil
  end
  if Character_ToAvatar then
    local ok, avatar = pcall(Character_ToAvatar, character)
    if ok and avatar then
      return avatar
    end
  end
  return character
end

local function readVector(reader, agent)
  if not reader then
    return nil
  end
  local ok, value = pcall(reader, agent)
  if not ok or value == nil then
    return nil
  end
  if VectorGetX and VectorGetY and VectorGetZ then
    local okX, x = pcall(VectorGetX, value)
    local okY, y = pcall(VectorGetY, value)
    local okZ, z = pcall(VectorGetZ, value)
    if okX and okY and okZ then
      return tonumber(x) or 0, tonumber(y) or 0, tonumber(z) or 0
    end
  end
  if type(value) == "table" then
    return tonumber(value.x) or 0, tonumber(value.y) or 0, tonumber(value.z) or 0
  end
  return nil
end

local function writeVector(agent, setter, x, y, z)
  if not setter then
    return
  end
  if Vector then
    local ok, made = pcall(Vector, x, y, z)
    if ok and made then
      if pcall(setter, agent, made) then
        return
      end
    end
  end
end

local function componentsOf(text)
  local numbers = {}
  for piece in string.gmatch(text or "", "[^,]+") do
    numbers[#numbers + 1] = tonumber(piece) or 0
  end
  return numbers
end

local function setLocked(value)
  if locked == value then
    return
  end
  locked = value
  if DialogPreventInput then
    DialogPreventInput(value)
  end
  if WidgetInputHandler_EnableInput then
    WidgetInputHandler_EnableInput(not value)
  end
end

local function say(text)
  print("Online Co-op: " .. text)
  if PauseDialogTimer then
    PauseDialogTimer(true)
  end
  if WidgetInputHandler_EnableInput then
    WidgetInputHandler_EnableInput(false)
  end
  if DialogBox_Okay then
    DialogBox_Okay(text, "Online Co-op")
  end
  if WidgetInputHandler_EnableInput then
    WidgetInputHandler_EnableInput(not locked)
  end
  if PauseDialogTimer then
    PauseDialogTimer(false)
  end
end

local function selectChoice(dialog, choice)
  local choices = DlgGetChoices and DlgGetChoices(dialog) or nil
  if type(choices) == "table" and table.getn then
    for index = 1, table.getn(choices) do
      if choiceId(choices[index], index) == choice then
        local raw = choices[index]
        local picked = raw
        if type(raw) == "table" and raw["Choice ID"] ~= nil then
          picked = raw["Choice ID"]
        end
        DialogInterface_SelectChoice(dialog, picked)
        return
      end
    end
  end
  local numeric = tonumber(choice)
  if numeric ~= nil and tostring(numeric) == choice then
    DialogInterface_SelectChoice(dialog, numeric)
    return
  end
  DialogInterface_SelectChoice(dialog, choice)
end

local function followScene(name)
  if name == nil or name == "" or name == sceneName or name == switchedTo then
    return
  end
  if not SubProject_Switch then
    return
  end
  switchedTo = name
  local script = name
  if string.sub(script, -4) ~= ".lua" then
    script = name .. ".lua"
  end
  pcall(SubProject_Switch, name, script)
end

local function followPose(text)
  if text == nil or text == "" then
    return
  end
  local numbers = componentsOf(text)
  if #numbers < 3 then
    return
  end
  local agent = playerAgent()
  if not agent then
    return
  end
  writeVector(agent, AgentSetWorldPos, numbers[1], numbers[2], numbers[3])
  if #numbers >= 6 then
    writeVector(agent, AgentSetWorldRot, numbers[4], numbers[5], numbers[6])
  end
end

local function publishPose()
  local agent = playerAgent()
  if not agent then
    return
  end
  local x, y, z = readVector(AgentGetWorldPos, agent)
  if not x then
    return
  end
  local rx, ry, rz = readVector(AgentGetWorldRot, agent)
  rx, ry, rz = rx or 0, ry or 0, rz or 0
  local pose = string.format(
    "%.2f,%.2f,%.2f,%.2f,%.2f,%.2f", x, y, z, rx, ry, rz
  )
  if pose == lastPose then
    return
  end
  lastPose = pose
  emit("pose", {pose})
end

local function publishScene()
  if sceneName == "" or sceneName == sentScene then
    return
  end
  sentScene = sceneName
  emit("scene", {sceneName})
end

local function onScene(name)
  if name == nil then
    return
  end
  sceneName = clean(name)
end

local function onChoices(id)
  local ids = choiceList(id)
  if #ids < 2 then
    return
  end
  openDialog = id
  openCount = #ids
  applied = ""
  emit("open", {id, unpack(ids)})
end

local function onSelect(id, choice)
  if applying or openDialog == nil or openCount < 2 then
    return
  end
  if tostring(id) ~= tostring(openDialog) then
    return
  end
  local state = readInbox()
  if not state or state.your_turn ~= "1" then
    return
  end
  emit("pick", {id, choiceId({["Choice ID"] = choice}, 1)})
end

local function onEnd(id)
  if openDialog ~= nil and tostring(id) == tostring(openDialog) then
    openDialog = nil
    openCount = 0
  end
end

local function tick()
  frame = frame + 1
  if not hooked then
    if Callback_ScenePreOpen then
      Callback_ScenePreOpen:Add(onScene)
    end
    if Callback_DialogOnChoices and Callback_DialogOnSelectChoice then
      Callback_DialogOnChoices:Add(onChoices)
      Callback_DialogOnSelectChoice:Add(onSelect)
      if Callback_DialogOnEnd then
        Callback_DialogOnEnd:Add(onEnd)
      end
      hooked = true
      print("Online Co-op: sync on")
    end
  end
  if frame % 8 ~= 0 then
    return
  end
  local state = readInbox()
  if not state or state.connected ~= "1" then
    setLocked(false)
    return
  end
  if state.driver == "1" then
    publishScene()
  end
  if state.message ~= shown and state.message ~= "" then
    shown = state.message
    say(state.message)
    return
  end
  if state.apply ~= "" and openDialog ~= nil and applied ~= state.apply then
    if tostring(state.dialog) == tostring(openDialog) then
      applied = state.apply
      applying = true
      setLocked(false)
      selectChoice(openDialog, state.apply)
      applying = false
      return
    end
  end
  if state.driver == "1" then
    setLocked(state.lock == "1")
    if state.lock ~= "1" and openDialog == nil then
      publishPose()
    end
    return
  end
  setLocked(true)
  if state.status == "follow" then
    followScene(state.scene)
    followPose(state.pose)
  end
end

local lastError = ""

local function safeTick()
  local ok, err = pcall(tick)
  if not ok and err ~= lastError then
    lastError = err
    print("Online Co-op: " .. tostring(err))
  end
end

function OnlineCoop_Start()
  if started then
    return
  end
  if not Callback_OnPostUpdate then
    print("Online Co-op: Callback_OnPostUpdate missing")
    return
  end
  started = true
  print("Online Co-op bridge " .. bridgeDir())
  Callback_OnPostUpdate:Add(safeTick)
end

OnlineCoop_Start()

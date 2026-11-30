-- Only smoke_rex.py, on its private server. Emulate a client laying out two
-- terminals from Rex's fractions. ONLY the production code can write bounds.
local sid, origin = rex.session_id, rex.block_id
assert(sid and origin and origin == rex.args.origin and
       assert(rex.call("server.status", {})).instance_id == rex.args.instance, "wrong fixture server/block")
local function own(id)
  assert(rex.session.own_block{session_id=sid, block_ids={assert(id)}, mode="request"})
end
local function grid(id, columns, rows)
  assert(rex.block.call("com.superlogical.terminal", "resize", {
    session_id=sid, block_id=id, args={columns=columns, rows=rows}
  }))
end
local cols, rows = 160, 60
own(origin); grid(origin, cols, rows)
local target = assert(tonumber(rex.args.expected))
local opened = assert(rex.invoke("codesnap", {refresh=0, path=rex.args.path}))
local bid = assert(opened.block_ids[1])
local function close(a, b) return math.abs(a-b) < 1e-6 end
local function bounds()
  for _, w in ipairs(assert(rex.session.view{session_id=sid}).windows) do
    if w.window_id == rex.args.window then
      assert(w.focused_block_id == bid, "lost test popup focus")
      for _, layer in ipairs(w.layers) do
        if layer.layer_id == opened.layer_id then
          local b = layer.bounds
          assert(b[3] <= 1 and b[4] <= 1 and close(b[1], (1-b[3])/2) and close(b[2], (1-b[4])/2))
          return b
        end
      end
    end
  end
  error("lost test popup")
end
local initial = bounds()  -- before the helper can use an owned popup measurement
assert(close(initial[3], 46/cols) and close(initial[4], 8/rows), "incorrect first compact frame")
own(bid)
local pc, pr
local function paint()
  local b = bounds()
  -- A simple, independent decoration model: the origin has 2 x 3 cells of
  -- chrome; the float has 2 x 4. Report only whole visible PTY cells.
  local c = math.max(1, math.floor((cols+2)*b[3] - 2 + 1e-7))
  local r = math.max(1, math.floor((rows+3)*b[4] - 4 + 1e-7))
  if c ~= pc or r ~= pr then grid(bid, c, r); pc, pr = c, r end
  return b
end
local function host(c, r)
  cols, rows = c, r; grid(origin, c, r); paint()
end
local function steady(check, description)
  local samples, old = 0, nil
  for _=1,60 do
    local b = paint()
    if check(b) then
      samples = old and close(old[3], b[3]) and close(old[4], b[4]) and samples+1 or 1
      if samples >= 8 then return end  -- longer than a resize debounce, including any echo
    else samples = 0 end
    old = b; rex.sleep(.04)
  end
  error(string.format("did not settle: %s; origin %dx%d, popup %dx%d", description, cols, rows, pc, pr))
end
local function compact()
  steady(function(b)
    local x = cols < 44 and close(b[3], 1) or pc == 44
    local y = rows-1 < 4 and close(b[4], 1) or pr == 4
    return x and y
  end, "44x4 or pane edge")
end
local function key(data)
  assert(rex.block.call("com.superlogical.terminal", "write", {session_id=sid, block_id=bid, args={data=data}}))
end
local function overview()
  steady(function(b)
    return close(b[4], .82) and (pc == target or (cols < target and close(b[3], 1)))
  end, "overview at content width or pane edge")
end
compact()
for _, size in ipairs({{71,50}, {81,59}, {50,34}, {280,80}}) do host(size[1], size[2]) end
compact()                       -- no growth with a larger window
host(280, 22); compact()        -- height-only change
host(280, 3); compact()         -- too short, but not too narrow
host(21, 70); compact()         -- too narrow, but not too short
host(62, 40); compact()         -- recover both axes
key("\r"); overview()
host(180, 70); overview()       -- a wider host doesn't buy more data
key("p"); overview()            -- jumping / reading processes leaves width alone
host(21, 30); overview()        -- independent cap, then recovery at the same content target
host(240, 70); overview()
key("\r"); compact()           -- collapse inside a large pane
assert(assert(rex.invoke("codesnap")).block_id == bid)
return {closed=bid}

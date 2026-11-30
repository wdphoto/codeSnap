-- Load with dofile("/absolute/path/to/rex/codesnap.lua"), or use rex do --action.
-- No keybindings, prompts, splits, or changes to another terminal's contents.
local src = debug.getinfo(1, "S").source:gsub("^@", "")
local dir = src:match("^(/.*)/rex/codesnap%.lua$")
local LABEL, SHELL = "codeSnap", "com.superlogical.terminal.shell"
-- IDs are proof of ownership only in this Lua instance; a matching label is not.
local owned = {}
local function checked(value, err)
  if value == nil then error(err or "Rex call failed", 0) end
  return value
end
-- Layout leaves already have window-relative coordinates, including in split layers.
local function leaf_rect(node, block_id)
  if not node then return end
  if node.block_id == block_id then return node.rect end
  if node.split then
    return leaf_rect(node.split.before, block_id) or leaf_rect(node.split.after, block_id)
  end
end

local function locate(view, origin)
  for _, window in ipairs(view.windows or {}) do
    for _, layer in ipairs(window.layers or {}) do
      local rect = leaf_rect(layer.layout, origin)
      if rect then
        -- Tiled zoom stays behind the card. A zoomed floating origin unzooms
        -- when the card takes focus: use its layout rect, not its zoomed grid.
        if origin == window.tiled_zoomed_block_id then rect = {0, 0, 1, 1} end
        return window, rect
      end
    end
  end
  error("The originating terminal is not in a window", 0)
end

local function opening_bounds(ctx, window, rect)
  local width, height = 0.36, 0.25  -- fallback until an owner supplies a grid
  if ctx.client_id and
      (window.zoomed_block_id ~= ctx.block_id or window.tiled_zoomed_block_id == ctx.block_id) then
    local grid = rex.block.call("com.superlogical.terminal", "size", {session_id=ctx.session_id, block_id=ctx.block_id})
    if grid and grid.owner == ctx.client_id and grid.columns and grid.columns > 0 and grid.rows and grid.rows > 0 then
      -- Match CARD_GRID + FRAME in codesnap/rex.py. Neither axis is a
      -- percentage floor. Python can trim the estimate once the popup exists.
      width = rect[3] * (44 + 2) / grid.columns
      height = rect[4] * (4 + 4) / grid.rows
    end
  end
  local w, h = math.min(width, rect[3]), math.min(height, rect[4])
  return {rect[1] + (rect[3] - w)/2, rect[2] + (rect[4] - h)/2, w, h}
end

rex.action{
  name = "codesnap", title = "codeSnap: Toggle Change Card",
  args = { path = "string?", helper = "string?", refresh = "integer?" },
  run = function(ctx, args)
    if args.refresh ~= nil and (args.refresh < 0 or args.refresh > 86400) then
      error("refresh must be 0 to 86400 seconds (0 = manual only)", 0)
    end
    local sid, origin = ctx.session_id, ctx.block_id
    if not sid or not origin then error("Invoke codeSnap from the intended terminal", 0) end
    local w, rect = locate(checked(rex.session.view{session_id=sid}), origin)
    local wid = w.window_id
    local key = sid .. "/" .. wid
    local prev, other = owned[key], nil
    for _, layer in ipairs(w.layers or {}) do
      local bs = layer.blocks or {}
      if layer.kind == "floating" and #bs == 1 and bs[1].label == LABEL
          and bs[1].flavor == SHELL then
        if prev and prev.layer == layer.layer_id and prev.block == bs[1].block_id then
          -- Minimize leaves a tab-corner button. Close only our block, not the
          -- whole layer: another pane might have joined it since session.view.
          local closed = checked(rex.call("block.close", {
            session_id=sid, block_id=prev.block, keep_last=true
          }))
          owned[key] = nil
          return closed
        end
        other = layer.layer_id
      end
    end
    owned[key] = nil
    -- A one-shot script/config reload has no proof of ownership. Don't close by label.
    if other then return {already_open=true, layer_id=other} end
    local helper = args.helper or (dir and dir .. "/bin/codesnap")
    if not helper or helper:sub(1,1) ~= "/" then error("Pass helper=/absolute/path/to/bin/codesnap", 0) end
    local path = args.path
    if not path then
      local p = checked(rex.block.call("com.superlogical.terminal", "process", {session_id=sid, block_id=origin}))
      path = (p.foreground or {}).cwd or (p.child or {}).cwd
    end
    if not path or path:sub(1,1) ~= "/" then error("Supply an absolute source path on this Rex host", 0) end
    -- Rex passes literal argv, not shell text: paths with spaces stay one argument.
    local command = {"/usr/bin/python3","-I","-B",helper,"--source",path,
      "--session",sid,"--window",wid,"--hosted","--origin-block",origin}
    if args.refresh ~= nil then
      table.insert(command, "--refresh")
      table.insert(command, string.format("%d", args.refresh))
    end
    local result = checked(rex.session.new_layer{
      session_id=sid, window_id=wid, bounds=opening_bounds(ctx, w, rect), focus=true,
      layout={block={flavor=SHELL, label=LABEL, options={
        shell="none", cwd=path, command=command,
        exit={on_completion=true, quick_exit_threshold_ms=0}
      }}}
    })
    owned[key] = {layer=result.layer_id, block=result.block_ids[1]}
    return result
  end,
}

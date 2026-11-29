-- Load with dofile("/absolute/path/to/rex/codesnap.lua"), or use rex do --action.
-- No keybindings, prompts, splits, or changes to another terminal's contents.
local src = debug.getinfo(1, "S").source:gsub("^@", "")
local dir = src:match("^(/.*)/rex/codesnap%.lua$")
local owned = {}
local function checked(value, err)
  if value == nil then error(err or "Rex call failed", 0) end
  return value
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
    local block = checked(rex.session.describe_block{session_id=sid, block_id=origin}).block
    local wid = block and block.window_id
    if not wid then error("The originating terminal is not in a window", 0) end
    local view = checked(rex.session.view{session_id=sid})
    local key = sid .. "/" .. wid
    for _, w in ipairs(view.windows or {}) do
      if w.window_id == wid then
        for _, layer in ipairs(w.layers or {}) do
          local bs = layer.blocks or {}
          if layer.kind == "floating" and #bs == 1 and bs[1].label == "codeSnap"
              and bs[1].flavor == "com.superlogical.terminal.shell" then
            local prev = owned[key]
            if prev and prev.layer == layer.layer_id and prev.block == bs[1].block_id then
              local closed = checked(rex.session.close_layer{session_id=sid, layer_id=prev.layer})
              owned[key] = nil
              return closed
            end
            -- A one-shot script/config reload has no proof of ownership. Don't close by label.
            return {already_open=true, layer_id=layer.layer_id}
          end
        end
        owned[key] = nil
        local helper = args.helper or (dir and dir .. "/bin/codesnap")
        if not helper or helper:sub(1,1) ~= "/" then error("Pass helper=/absolute/path/to/bin/codesnap", 0) end
        local path = args.path
        if not path then
          local p = checked(rex.block.call("com.superlogical.terminal", "process", {session_id=sid, block_id=origin}))
          path = (p.foreground or {}).cwd or (p.child or {}).cwd
        end
        if not path or path:sub(1,1) ~= "/" then error("Supply an absolute source path on this Rex host", 0) end
        local command = {"/usr/bin/python3","-I","-B",helper,"--source",path,
          "--session",sid,"--window",wid,"--hosted"}
        if args.refresh ~= nil then
          table.insert(command, "--refresh")
          table.insert(command, string.format("%d", args.refresh))
        end
        local result = checked(rex.session.new_layer{
          session_id=sid, window_id=wid, bounds={0.625,0.73,0.36,0.25}, focus=false,
          layout={block={flavor="com.superlogical.terminal.shell", label="codeSnap", options={
            shell="none", cwd=path, command=command,
            exit={on_completion=true, quick_exit_threshold_ms=0}
          }}}
        })
        owned[key] = {layer=result.layer_id, block=result.block_ids[1]}
        return result
      end
    end
    error("Originating window closed before launch", 0)
  end,
}

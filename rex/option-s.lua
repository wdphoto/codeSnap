-- Opt-in account config entry point. For the palette action alone, load codesnap.lua.
local dir = assert(debug.getinfo(1, "S").source:gsub("^@", ""):match("^(/.*/)option%-s%.lua$"),
  "Load option-s.lua using its absolute path")
dofile(dir .. "codesnap.lua")
rex.bind("alt+s", "codesnap")

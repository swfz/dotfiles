-- Rex config migrated from ~/.tmux.conf (prefix ctrl+t) and iTerm2.

-- cmd+k: clear the terminal (user's choice); session picker moves to shift+cmd+k
rex.bind("cmd+k", "com.superlogical.terminal.clear")
rex.bind("shift+cmd+k", "session.switch")

-- tmux: ~/.tmux.conf
rex.bind("ctrl+t>ctrl+t", "pane.send_key", { key = "ctrl+t" })
rex.bind("ctrl+t>s", "pane.split", { direction = "down" })
rex.bind("ctrl+t>v", "pane.split", { direction = "right" })
rex.bind("ctrl+t>h", "pane.focus", { direction = "left" })
rex.bind("ctrl+t>j", "pane.focus", { direction = "down" })
rex.bind("ctrl+t>k", "pane.focus", { direction = "up" })
rex.bind("ctrl+alt+h", "pane.focus", { direction = "left" })
rex.bind("ctrl+alt+j", "pane.focus", { direction = "down" })
rex.bind("ctrl+alt+k", "pane.focus", { direction = "up" })
rex.bind("ctrl+alt+l", "pane.focus", { direction = "right" })
rex.bind("ctrl+t>shift+a", "client.tab.rename")
rex.bind("ctrl+t>p", "client.tab.previous")
rex.bind("ctrl+t>n", "client.tab.next")
rex.bind("alt+.", "client.tab.next")
rex.bind("alt+,", "client.tab.previous")
rex.bind("ctrl+t>m", "pane.zoom")
-- tmux default (not in .tmux.conf): prefix c = new-window
rex.bind("ctrl+t>c", "client.tab.new")

-- repeat mode for tmux `bind -r` bindings (ctrl+t then r; enter/escape leaves)
rex.mode("repeat", { exclusive = true })
rex.bind("ctrl+t>r", "client.mode.enter", { name = "repeat" })
rex.bind("repeat/enter", "client.mode.exit")
rex.bind("repeat/escape", "client.mode.exit")
rex.bind("repeat/ctrl+h", "pane.resize", { amount = 3, direction = "left" })
rex.bind("repeat/ctrl+j", "pane.resize", { amount = 3, direction = "down" })
rex.bind("repeat/ctrl+k", "pane.resize", { amount = 3, direction = "up" })
rex.bind("repeat/ctrl+l", "pane.resize", { amount = 3, direction = "right" })

-- tmux `bind -r`: ctrl+t>ctrl+{h,j,k,l} resizes once, then stays in repeat mode
-- so ctrl+{h,j,k,l} keeps resizing without the prefix (enter/escape leaves).
-- Rex modes have no timeout, so unlike tmux's repeat-time it never leaves on its own.
for key, direction in pairs({ h = "left", j = "down", k = "up", l = "right" }) do
    local name = "resize_repeat_" .. direction
    rex.action{
        name = name,
        title = "Resize Pane " .. direction .. " (repeat)",
        run = function()
            rex.client.queue("pane.resize", { amount = 3, direction = direction })
            rex.client.queue("client.mode.enter", { name = "repeat" })
        end,
    }
    rex.bind("ctrl+t>ctrl+" .. key, name)
end

-- AI agent usage picker (shift+cmd+u / mobile Key Bar F12)
local function agent_usage_cmd()
    local home = os.getenv("HOME")
    if home and home ~= "" then
        local local_bin = home .. "/dotfiles/bin/agent-usage"
        local f = io.open(local_bin, "r")
        if f then
            f:close()
            return local_bin
        end
    end
    return "agent-usage"
end

local function show_error_picker(title, message)
    rex.ui.pick{
        title = title,
        items = {
            {
                id = "error",
                title = "Failed to load agent usage",
                detail = "error",
                subtitle = message,
                icon = "gear",
            },
        },
    }
end

rex.action{
    name = "agent_usage",
    title = "Show AI Agent Usage",
    run = function()
        local r, err = rex.exec({ agent_usage_cmd(), "--format", "json" }, { timeout = 18 })
        if not r then
            show_error_picker("AI Agent Usage", err or "failed to execute agent-usage")
            return
        end
        if not r.ok then
            local msg = (r.stderr and r.stderr ~= "" and r.stderr) or ("exit code " .. tostring(r.code))
            show_error_picker("AI Agent Usage", msg)
            return
        end

        local data, decode_err = rex.json.decode(r.stdout)
        if not data or type(data.items) ~= "table" then
            show_error_picker("AI Agent Usage", decode_err or "invalid JSON from agent-usage")
            return
        end

        rex.ui.pick{
            title = "AI Agent Usage",
            placeholder = "Filter agents...",
            items = data.items,
        }
    end,
}

rex.bind("shift+cmd+u", "agent_usage")
rex.bind("f12", "agent_usage")

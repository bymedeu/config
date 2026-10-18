local M = {}
local editing_windows = {}

local function is_editor(win)
	if not win or not vim.api.nvim_win_is_valid(win) then
		return false
	end
	local buf = vim.api.nvim_win_get_buf(win)
	return vim.api.nvim_win_get_config(win).relative == ""
		and vim.bo[buf].buftype == ""
		and vim.api.nvim_buf_get_name(buf) ~= ""
end

-- Remember the last real editing window per tab, including when a sidebar
-- receives focus. Never use a tree, terminal or unnamed scratch as the source.
vim.api.nvim_create_autocmd({ "WinEnter", "BufEnter" }, {
	group = vim.api.nvim_create_augroup("SidebarEditingWindow", { clear = true }),
	callback = function()
		local win = vim.api.nvim_get_current_win()
		if is_editor(win) then
			editing_windows[vim.api.nvim_get_current_tabpage()] = win
		end
	end,
})

local function editing_window()
	local tab = vim.api.nvim_get_current_tabpage()
	local current = vim.api.nvim_get_current_win()
	if is_editor(current) then
		return current
	end
	local previous = editing_windows[tab]
	if is_editor(previous) and vim.api.nvim_win_get_tabpage(previous) == tab then
		return previous
	end
	for _, win in ipairs(vim.api.nvim_tabpage_list_wins(tab)) do
		if is_editor(win) then
			return win
		end
	end
end

function M.files()
	local win = editing_window()
	if win then
		vim.api.nvim_set_current_win(win)
	end
	local aerial = package.loaded.aerial
	if aerial then
		aerial.close_all()
	end
	require("neo-tree.command").execute({
		action = "focus",
		source = "filesystem",
		position = "left",
		dir = vim.fn.getcwd(),
	})
end

function M.outline()
	local win = editing_window()
	if not win then
		vim.notify("Open a file before showing its outline", vim.log.levels.INFO)
		return
	end
	vim.api.nvim_set_current_win(win)
	require("neo-tree.command").execute({ action = "close" })
	require("aerial").open({ focus = true, direction = "left" })
end

return M

return {
	"stevearc/aerial.nvim",
	dependencies = {
		"nvim-treesitter/nvim-treesitter",
		"nvim-tree/nvim-web-devicons",
	},
	opts = {
		backends = { "treesitter", "lsp", "markdown" },
		attach_mode = "global",
		layout = {
			default_direction = "left",
			placement = "edge",
			width = 35,
			min_width = 35,
			max_width = 35,
			resize_to_content = false,
		},
		show_guides = true,
	},
}

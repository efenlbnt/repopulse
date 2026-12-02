# Terminal demo for the README: `vhs docs/demo.tape` (vhs 0.12), run from the repo root.
# GITHUB_TOKEN is read from .env by RepoPulse itself; no secret is typed here.

Output docs/media/demo.gif

Set Shell zsh
Set Theme "Catppuccin Mocha"
Set FontSize 14
Set Width 1200
Set Height 860
Set Padding 20
Set TypingSpeed 40ms

# Setup off-camera: activate the venv (so the command is plain `repopulse`)
# and warm the cache once so the recorded run is fast.
Hide
Type "source .venv/bin/activate && export PS1='$ '"
Enter
Type "repopulse analyze fastapi/fastapi --since 90d > /dev/null 2>&1"
Enter
Wait@180s /^\$\s*$/
Type "clear"
Enter
Show

Type "repopulse analyze fastapi/fastapi --since 90d"
Sleep 500ms
Enter
Wait@60s /^\$\s*$/
Sleep 8s

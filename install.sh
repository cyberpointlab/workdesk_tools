#!/usr/bin/env bash
# Links the workdesk commands into ~/.local/bin. Safe to run again.
set -euo pipefail
DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN="${HOME}/.local/bin"
mkdir -p "$BIN"
for tool in project scope findings health cheatsheet; do
  ln -sfn "$DIR/$tool/$tool.py" "$BIN/$tool"
  echo "  $tool -> $DIR/$tool/$tool.py"
done
ln -sfn "$DIR/dashboard/workdesk" "$BIN/workdesk"
echo "  workdesk -> $DIR/dashboard/workdesk  (needs 'uv'; the first run builds the environment)"
ln -sfn "$DIR/repository/repository" "$BIN/repository"
echo "  repository -> $DIR/repository/repository  (needs 'uv'; the first run builds the environment)"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Add $BIN to PATH." ;; esac
echo "For the Ctrl-x s key in zsh add to ~/.zshrc:  eval \"\$(cheatsheet zsh)\""

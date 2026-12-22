#!/usr/bin/env bash
# Removes Row-Bot's application files for the current user: every release,
# state.json, the command and the desktop entry. User data in ~/.row-bot (or
# ROW_BOT_DATA_DIR) is left untouched.
set -euo pipefail

APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/row-bot"
BIN_HOME="${HOME}/.local/bin"
DESKTOP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"

rm -f "$BIN_HOME/row-bot"
rm -f "$DESKTOP_HOME/ai.row-bot.RowBot.desktop" "$DESKTOP_HOME/ai.row-bot.RowBot.OpenLink.desktop"
rm -f "$ICON_HOME/row-bot.png"
rm -rf "$APP_HOME"

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_HOME" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true

# What stays (S10): the data folder and the person's files, with their sizes.
echo "Row-Bot application files removed. These stay on this computer:"
DATA_DIR="${ROW_BOT_DATA_DIR:-$HOME/.row-bot}"
FILES_DIR="$HOME/Documents/Row-Bot"
if [ -d "$DATA_DIR" ]; then
  echo "  Chats, memories, settings and downloads: $DATA_DIR ($(du -sh "$DATA_DIR" 2>/dev/null | cut -f1))"
fi
if [ -d "$FILES_DIR" ]; then
  echo "  Your files: $FILES_DIR ($(du -sh "$FILES_DIR" 2>/dev/null | cut -f1))"
fi
echo "Delete them yourself if you no longer need them."

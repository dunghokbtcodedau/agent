#!/usr/bin/env bash

set -e

SESSION="agent"
REPO="https://github.com/dunghokbtcodedau/agent.git"
DIR="$HOME/agent"

echo "==> Detecting package manager..."

install_pkg() {
    if command -v apt >/dev/null 2>&1; then
        sudo apt update
        sudo apt install -y "$@"
    elif command -v apk >/dev/null 2>&1; then
        sudo apk add "$@"
    elif command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y "$@"
    elif command -v yum >/dev/null 2>&1; then
        sudo yum install -y "$@"
    else
        echo "Unsupported package manager."
        exit 1
    fi
}

command -v git >/dev/null || install_pkg git
command -v tmux >/dev/null || install_pkg tmux
command -v python3 >/dev/null || install_pkg python3

if [ -d "$DIR" ]; then
    echo "==> Removing old repository..."
    rm -rf "$DIR"
fi

echo "==> Cloning repository..."
git clone "$REPO" "$DIR"

if tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "==> Killing old tmux session..."
    tmux kill-session -t "$SESSION"
fi

echo "==> Creating tmux session..."

tmux new-session -d -s "$SESSION"

tmux send-keys -t "$SESSION" \
"cd $DIR && python3 agent.py --url https://panel.netcat.dpdns.org/ --key glz_7f999792baeda983d2363b0d9b6dae4009ebb8ba099428da --interval 2" C-m

echo
echo "======================================="
echo "Agent started!"
echo "Session : $SESSION"
echo
echo "View:"
echo "  tmux attach -t agent"
echo
echo "Detach:"
echo "  Ctrl+B rồi nhấn D"
echo
echo "List sessions:"
echo "  tmux ls"
echo
echo "Stop:"
echo "  tmux kill-session -t agent"
echo "======================================="

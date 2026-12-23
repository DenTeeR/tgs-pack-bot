#!/usr/bin/env bash
# Installs tgs-pack-bot with Docker. Run it again (or type tgs-pack-bot) to manage the bot.
# Messages are in English because many SSH terminals cannot display Persian properly.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/DenTeeR/tgs-pack-bot.git}"
DIR=/opt/tgs-pack-bot
API="${BOT_API_URL:-https://api.telegram.org}"
SHORTCUT=/usr/local/bin/tgs-pack-bot

say()  { printf '\033[1;36m» %s\033[0m\n' "$*"; }
good() { printf '\033[1;32m✔ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m✘ %s\033[0m\n' "$*" >&2; exit 1; }

# Prompts read the terminal itself, so "curl … | bash" works too.
ask() {
  local answer
  read -rp "$1" answer </dev/tty || die "No answer received."
  printf '%s' "${answer//[[:space:]]/}"
}

compose() { (cd "$DIR" && docker compose "$@"); }

setting() { sed -n "s/^$1=//p" "$DIR/.env" 2>/dev/null | head -n1; }

save_settings() {
  (
    umask 077
    printf 'BOT_TOKEN=%s\nOWNER_ID=%s\n' "$1" "$2" >"$DIR/.env.new"
    if [[ -n "${BOT_API_URL:-}" ]]; then printf 'BOT_API_URL=%s\n' "$BOT_API_URL" >>"$DIR/.env.new"; fi
  )
  mv "$DIR/.env.new" "$DIR/.env"
}

install_packages() {
  if command -v apt-get >/dev/null; then
    apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" >/dev/null
  elif command -v dnf >/dev/null; then
    dnf install -y -q "$@"
  else
    die "Please install these yourself and run the script again: $*"
  fi
}

prepare_server() {
  local missing=() tool
  for tool in git curl; do
    command -v "$tool" >/dev/null || missing+=("$tool")
  done
  if ((${#missing[@]})); then
    say "Installing ${missing[*]}"
    install_packages "${missing[@]}"
  fi
  if ! command -v docker >/dev/null; then
    say "Installing Docker (official script from get.docker.com)"
    curl -fsSL https://get.docker.com | sh
  fi
  if ! docker compose version >/dev/null 2>&1; then
    say "Installing Docker Compose"
    install_packages docker-compose-plugin || install_packages docker-compose-v2 \
      || die "Docker Compose could not be installed."
  fi
  if ! docker info >/dev/null 2>&1; then
    systemctl enable --now docker >/dev/null 2>&1 || true
    docker info >/dev/null 2>&1 || die "Docker is installed but not running."
  fi
}

fetch_code() {
  if [[ -d "$DIR/.git" ]]; then
    say "Getting the latest version"
    git -C "$DIR" pull -q --ff-only || die "Update failed. Were files in $DIR changed by hand?"
  elif [[ -e "$DIR" ]]; then
    die "$DIR already exists but was not made by this script. Move it away first."
  else
    say "Downloading the bot to $DIR"
    git clone -q "$REPO_URL" "$DIR" || die "Download failed."
  fi
  ln -sf "$DIR/install.sh" "$SHORTCUT"
}

# Prints the bot's username. Fails with 1 for a refused token and 2 when Telegram is unreachable.
bot_username() {
  local reply
  # The address goes in through stdin so the token never shows up in the process list.
  reply=$(printf 'url = "%s/bot%s/getMe"\n' "$API" "$1" | curl -sS -m 20 -K -) || return 2
  [[ "$reply" =~ \"username\":\ ?\"([A-Za-z0-9_]+)\" ]] || return 1
  printf '%s' "${BASH_REMATCH[1]}"
}

configure() {
  local token owner username status
  while true; do
    token=$(ask "Bot token from @BotFather: ")
    if [[ ! "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]]; then
      warn "That does not look like a token. Example: 123456789:AAE..."
      continue
    fi
    status=0
    username=$(bot_username "$token") || status=$?
    case $status in
      0) good "Connected to @$username"; break ;;
      1) warn "Telegram did not accept this token. Copy it again from @BotFather." ;;
      *) die "This server cannot reach Telegram ($API)." ;;
    esac
  done
  owner=$(ask_owner "Your numeric Telegram ID (press Enter if you don't know it): " optional)
  save_settings "$token" "$owner"
}

ask_owner() {
  local owner
  while true; do
    owner=$(ask "$1")
    if [[ "$owner" =~ ^[0-9]+$ || ( -z "$owner" && "${2:-}" == optional ) ]]; then
      printf '%s' "$owner"
      return
    fi
    warn "Numbers only, for example 123456789." >&2
  done
}

start_bot() {
  say "Building and starting the bot (the first time takes a few minutes)"
  compose up -d --build --force-recreate --quiet-pull || die "Docker could not build or start the bot."
  for _ in {1..30}; do
    if [[ "$(compose logs --no-log-prefix bot 2>&1)" == *"Start polling"* ]]; then
      good "The bot is running."
      return
    fi
    sleep 1
  done
  compose logs --tail 20 --no-log-prefix bot
  die "The bot did not start. The reason is in the log above."
}

finish_owner() {
  [[ -z "$(setting OWNER_ID)" ]] || return 0
  warn "One step left: send /start to your bot. It replies with your numeric ID."
  save_settings "$(setting BOT_TOKEN)" "$(ask_owner "Enter that ID here: ")"
  start_bot
}

deploy() {
  start_bot
  finish_owner
  good "Done. Send your bot a zip of .tgs files."
  echo "  Manage it any time with: tgs-pack-bot"
}

uninstall() {
  local answer
  answer=$(ask "Remove the bot, its settings and its pack list from this server? Packs on Telegram stay. [y/N] ")
  [[ "$answer" == [yY] ]] || { say "Nothing was removed."; return; }
  compose down --rmi local --volumes
  rm -rf -- "$DIR"
  rm -f -- "$SHORTCUT"
  good "Removed."
}

menu() {
  printf '\n  tgs-pack-bot\n\n  1) Update\n  2) Change token or owner ID\n  3) Restart\n  4) Show log\n  5) Uninstall\n  0) Exit\n\n'
  case "$(ask "Choose: ")" in
    1) fetch_code; deploy ;;
    2) configure; deploy ;;
    3) start_bot ;;
    4) compose logs --tail 100 --no-log-prefix bot ;;
    5) uninstall ;;
    0) ;;
    *) die "Unknown choice." ;;
  esac
}

main() {
  ((EUID == 0)) || die "Run this as root (use sudo)."
  prepare_server
  if [[ -n "$(setting BOT_TOKEN)" ]]; then
    menu
  else
    fetch_code
    configure
    deploy
  fi
}

# On one line, so an update that replaces this file cannot affect the running copy.
main "$@"; exit

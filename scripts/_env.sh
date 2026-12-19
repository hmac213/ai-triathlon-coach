# Shared setup, sourced by the other scripts.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load the API key from .env if there is one (backend/.env or repo root).
# Variables already set in your shell win.
for env_file in "$ROOT/backend/.env" "$ROOT/.env"; do
  if [ -f "$env_file" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in ''|\#*) continue ;; esac
      line="${line#export }"
      key="${line%%=*}"
      value="${line#*=}"
      value="${value%\"}"; value="${value#\"}"
      value="${value%\'}"; value="${value#\'}"
      [ -z "${!key+x}" ] && export "$key=$value"
    done < "$env_file"
  fi
done

need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Missing '$1'. $2" >&2
    exit 1
  }
}

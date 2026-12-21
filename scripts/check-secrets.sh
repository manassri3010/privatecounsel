#!/bin/sh
# Stops docker compose from starting a service whose secret is empty or still the .env.example placeholder
# (#77). Run by the check-*-secrets services in docker-compose.yml. Usage: check-secrets.sh NAME...
# The value is never printed: a log of a failed start shouldn't contain a secret.
status=0
for name in "$@"; do
  value=$(printenv "$name" || true)
  case "$value" in
    "" | change-me)
      echo "Refusing to start: $name in .env is empty or still 'change-me'." >&2
      echo "  Generate one with: openssl rand -hex 32" >&2
      status=1 ;;
  esac
done
[ "$status" -eq 0 ] && echo "Secrets checked: $*"
exit "$status"

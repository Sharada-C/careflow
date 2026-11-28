#!/usr/bin/env sh
# Regenerate synthetic data inside the running backend container.
set -e
docker compose exec backend python -m app.synthetic.generate --patients "${1:-30000}" --days "${2:-90}" --reset

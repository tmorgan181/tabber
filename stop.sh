#!/usr/bin/env bash
curl -s -X POST -H "X-Tabber: 1" http://127.0.0.1:8000/quit >/dev/null && echo "Tabber stopped." || echo "Tabber was not running."

#!/bin/zsh
set -e

script_dir="${0:A:h}"
cd "$script_dir"

if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install '.[web]'
fi

exec .venv/bin/python -m imu_recorder capture-ble \
  --name WT \
  --duration 0 \
  --reconnect \
  --poll-extra quaternion,temperature,battery \
  --web

#!/bin/bash
set -e
cd -- "$(dirname -- "$0")"
exec ./Colab一键训练.command --resume "$@"

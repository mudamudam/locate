#!/bin/bash
cd "$(dirname "$0")"
export LD_LIBRARY_PATH=/home/ad/sgzn/locate/S7-locate/release:$LD_LIBRARY_PATH
./S7_main
